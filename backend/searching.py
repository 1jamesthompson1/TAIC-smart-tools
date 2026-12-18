"""Module enabling semantic search and embedding.

This module is used by the semantic search tool.
"""

import contextvars
import logging
import os
import time
from dataclasses import asdict, dataclass, field
from dataclasses import replace as dataclass_replace
from typing import Any, ClassVar, Literal

# Context var so embedding logs can include user even though LanceDB calls
# generate_embeddings without explicit user param.
_current_user: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "current_user",
    default=None,
)

import lancedb  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import plotly.express as px  # noqa: E402
import plotly.graph_objects as go  # noqa: E402
from lancedb.embeddings.base import TextEmbeddingFunction  # noqa: E402
from lancedb.embeddings.registry import register  # noqa: E402
from lancedb.embeddings.utils import TEXT  # noqa: E402
from openai import APITimeoutError  # noqa: E402
from rich import print as rich_print  # noqa: E402
from rich import table  # noqa: E402

from .azure_ai import get_credential, get_openai_client  # noqa: E402

logger = logging.getLogger(__name__)

# Canonical transport-mode codes used by the vector database and the API.
MODE_LABELS: dict[str, str] = {"0": "aviation", "1": "rail", "2": "maritime"}
MODE_IDS: dict[str, str] = {label.title(): code for code, label in MODE_LABELS.items()}


def _sql_string(value: str) -> str:
    """Quote a value as a SQL string literal.

    LanceDB/DataFusion treats double-quoted values as column identifiers, so
    string literals must use single quotes with internal quotes escaped.

    Parameters:
        value: Value to quote.

    Returns:
        str: SQL string literal, including surrounding single quotes.
    """
    return "'" + str(value).replace("'", "''") + "'"


# This has to be added in manually unless https://github.com/lancedb/lancedb/issues/2518 is resolved
@register("azure-ai-text")
class AzureAITextEmbeddingFunction(TextEmbeddingFunction):
    """An embedding function that uses the Azure OpenAI API.

    https://learn.microsoft.com/en-us/azure/ai-foundry/openai/how-to/embeddings

    - AZURE_OPENAI_ENDPOINT: The Azure OpenAI endpoint (including /openai/v1/).
    - Authentication uses the application's Microsoft Entra identity.

    Attributes:
        name: The name of the model you want to use from the model catalog.

    Examples:
        Usage example:

        ```python
        import lancedb
        import pandas as pd
        from lancedb.pydantic import LanceModel, Vector
        from lancedb.embeddings import get_registry

        model = get_registry().get("azure-ai-text").create(name="embed-v-4-0")

        class TextModel(LanceModel):
            text: str = model.SourceField()
            vector: Vector(model.ndims()) = model.VectorField()

        df = pd.DataFrame({"text": ["hello world", "goodbye world"]})
        db = lancedb.connect("lance_example")
        tbl = db.create_table("test", schema=TextModel, mode="overwrite")

        tbl.add(df)
        rs = tbl.search("hello").limit(1).to_pandas()
        #           text                                             vector  _distance
        # 0  hello world  [-0.018188477, 0.0134887695, -0.013000488, 0.0...   0.841431
        ```
    """

    name: str
    client: ClassVar = None

    def ndims(self) -> int:
        """Return the number of dimensions used.

        Checks the embedding model used and returns the number of dimensions.

        Returns:
            int: Number of dimensions for the embedding model.

        Raises:
            ValueError: If unknown model.
        """
        if self.name == "embed-v-4-0":
            return 1536
        if self.name in {"Cohere-embed-v3-english", "Cohere-embed-v3-multilingual"}:
            return 1024
        if self.name == "text-embedding-ada-002":
            return 1536
        if self.name == "text-embedding-3-large":
            return 3072
        if self.name == "text-embedding-3-small":
            return 1536
        msg = f"Unknown model name: {self.name}"
        raise ValueError(msg)

    def compute_query_embeddings(self, query: str, *_args, **_kwargs) -> list[np.array]:
        """Calculate embedding for given query string.

        Wrapper for compute_source_embeddings.

        Parameters:
            query: Text to search.

        Returns:
            Embedding of the query parameter.
        """
        return self.compute_source_embeddings(query, input_type="query")

    def compute_source_embeddings(
        self,
        texts: TEXT,
        *_args,
        **kwargs,
    ) -> list[np.array]:
        """Calculate embedding for given texts parameter.

        Sanitize texts and return the embedding of the texts parameter.
        Wrapper for generate_embeddings.

        Parameters:
            texts: The texts to embed.

        Returns:
            Embedding of the texts parameter.
        """
        texts = self.sanitize_input(texts)
        input_type = (
            kwargs.get("input_type") or "document"
        )  # assume source input type if not passed by `compute_query_embeddings`
        return self.generate_embeddings(texts, input_type=input_type)

    def generate_embeddings(  # noqa: PLR0914
        self,
        texts: list[str] | np.ndarray,
        *_args,
        **kwargs,
    ) -> list[np.array]:
        """Get the embeddings for the given texts.

        Parameters:
            texts: The texts to embed.

        Returns:
            list: Embedding

        Raises:
            ValueError: If texts parameter is an np.ndarray with the wrong data type.
            TimeoutError: If embedding request exceeds timeout.
        """
        AzureAITextEmbeddingFunction._init_client()

        if isinstance(texts, np.ndarray):
            if texts.dtype != object:
                msg = (
                    "AzureAITextEmbeddingFunction only supports input of strings for numpy \
                        arrays."
                )
                raise ValueError(
                    msg,
                )
            texts = texts.tolist()

        # batch process so that no more than 96 texts are sent at once.
        batch_size = 96
        embeddings = []
        total_batches = (len(texts) + batch_size - 1) // batch_size
        embed_timeout = int(os.getenv("EMBED_TIMEOUT_SECONDS", "30"))
        input_type = kwargs.pop("input_type", "document")
        active_user = _current_user.get()
        user_suffix = f" user={active_user}" if active_user else ""
        overall_start = time.perf_counter()
        logger.info(
            "Generating embeddings: model=%s input_type=%s texts=%d batches=%d timeout=%ds%s",
            self.name,
            input_type,
            len(texts),
            total_batches,
            embed_timeout,
            user_suffix,
        )
        for i in range(0, len(texts), batch_size):
            batch = texts[i : i + batch_size]
            batch_idx = i // batch_size + 1
            batch_start = time.perf_counter()
            try:
                # Let the OpenAI SDK enforce the timeout. Running this in a
                # helper thread with future.result(timeout=...) would still
                # wait for the hung request when the executor shuts down.
                rs = AzureAITextEmbeddingFunction.client.embeddings.create(
                    input=batch,
                    model=self.name,
                    dimensions=self.ndims(),
                    timeout=embed_timeout,
                    **kwargs,
                )
            except APITimeoutError:
                elapsed = time.perf_counter() - batch_start
                logger.exception(
                    "Embedding batch %d/%d TIMEOUT after %.2fs (timeout=%ds model=%s%s). "
                    "Azure endpoint: %s — check AZURE_OPENAI_ENDPOINT / network / managed identity role.",
                    batch_idx,
                    total_batches,
                    elapsed,
                    embed_timeout,
                    self.name,
                    user_suffix,
                    os.getenv("AZURE_OPENAI_ENDPOINT", "<not set>"),
                )
                msg = (
                    f"Embedding request timed out after {embed_timeout}s "
                    f"(batch {batch_idx}/{total_batches}, model={self.name}). "
                    "This usually means the Azure OpenAI endpoint is unreachable or slow."
                )
                raise TimeoutError(msg) from None
            except Exception:
                elapsed = time.perf_counter() - batch_start
                logger.exception(
                    "Embedding batch %d/%d FAILED after %.2fs: model=%s%s",
                    batch_idx,
                    total_batches,
                    elapsed,
                    self.name,
                    user_suffix,
                )
                raise
            else:
                embeddings.extend(emb.embedding for emb in rs.data)
        overall_elapsed = time.perf_counter() - overall_start
        logger.info(
            "Embedding generation completed in %.2fs: total=%d batches=%d model=%s%s",
            overall_elapsed,
            len(embeddings),
            total_batches,
            self.name,
            user_suffix,
        )
        return embeddings

    @staticmethod
    def _init_client():
        if AzureAITextEmbeddingFunction.client is None:
            endpoint = os.getenv("AZURE_OPENAI_ENDPOINT")
            logger.debug(
                "Initializing OpenAI embeddings client: endpoint=%s auth=managed-identity",
                endpoint or "<not set>",
            )
            if not endpoint:
                logger.error("AZURE_OPENAI_ENDPOINT not found in environment variables")
                msg = "AZURE_OPENAI_ENDPOINT not found in environment variables"
                raise ValueError(msg)

            try:
                AzureAITextEmbeddingFunction.client = get_openai_client(endpoint)
                logger.debug(
                    "OpenAI embeddings client initialized successfully: endpoint=%s",
                    endpoint,
                )
            except Exception:
                logger.error("Failed to initialize OpenAI embeddings client")  # noqa: TRY400
                raise


@dataclass(frozen=True)
class SearchParams:
    """Search parameters shared by the tools, web API, and stored logs.

    Attributes:
        query (str): Query
        search_type: (str): Type of search (fts or vector)
        year_range (tuple[int, int]): Year range for the search
        document_type (list[str]): Document type
        modes (list[str]): Modes to include
        agencies (list[str]): Investigation agencies to include
        location (str | None): Location text to filter by.
        occurrence_type (list[str]): Occurrence/event types to include.
        fatalities_range (tuple[int, int] | None): Fatalities count range.
        injuries_range (tuple[int, int] | None): Injuries count range.
    """

    query: str
    search_type: Literal["fts", "vector"] | None
    year_range: tuple[int, int]
    document_type: list[str]
    modes: list[str]
    agencies: list[str]
    location: str | None = None
    occurrence_type: list[str] = field(default_factory=list)
    fatalities_range: tuple[int, int] | None = None
    injuries_range: tuple[int, int] | None = None
    metadata_filter: str | None = None
    report_ids: list[str] = field(default_factory=list)
    agency_ids: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        """Return the parameters as a plain dictionary.

        Returns:
            dict[str, Any]: Field name to value.
        """
        return asdict(self)

    def replace(self, **changes: Any) -> "SearchParams":
        """Return a copy with selected fields changed.

        Args:
            **changes: Field values to replace.

        Returns:
            SearchParams: Updated parameters.
        """
        return dataclass_replace(self, **changes)


class Searcher:
    """Manage knowledge search functionality."""

    def __init__(self, db_uri: str, table_name: str):
        """Constructor.

        Parameters:
            db_uri: URI of the database to search.
            table_name: Name of the table to search.

        Raises:
            ValueError: If fails to open table.
        """
        logger.info("Creating Searcher: db_uri=%s table=%s", db_uri, table_name)
        connect_kwargs = {}
        if str(db_uri).startswith("az://"):
            account_name = os.getenv("AZURE_STORAGE_ACCOUNT_NAME")
            if not account_name:
                msg = "AZURE_STORAGE_ACCOUNT_NAME is required for az:// vector DB URIs"
                raise ValueError(msg)
            # Pass an explicit bearer token so LanceDB uses the same Entra
            # identity as the rest of the app instead of looking for a service
            # principal in the environment. The token is short-lived; this is
            # intended for CI where the vector DB is read remotely.
            storage_token = (
                get_credential()
                .get_token(
                    "https://storage.azure.com/.default",
                )
                .token
            )
            connect_kwargs["storage_options"] = {
                "bearer_token": storage_token,
                "account_name": account_name,
            }
            logger.info("LanceDB Azure URI: using Microsoft Entra token")
        self.vector_db = lancedb.connect(db_uri, **connect_kwargs)
        logger.info(
            "LanceDB connected: uri=%s tables=%s",
            db_uri,
            self.vector_db.list_tables().tables,
        )
        try:
            self.all_document_types_table = self.vector_db.open_table(table_name)
            logger.info("Opened table '%s' successfully", table_name)
        except ValueError as e:
            logger.exception(
                "Error opening table '%s': %s. Available tables: %s",
                table_name,
                e,  # noqa: TRY401
                self.vector_db.list_tables().tables,
            )
            raise

        try:
            self.report_text_table = self.vector_db.open_table("report_text")
            logger.info("Opened report_text table")
        except ValueError:
            logger.warning("report_text table not found — report_text search disabled")
            self.report_text_table = None

        self.last_updated = self.all_document_types_table.list_versions()[-1][
            "timestamp"
        ].strftime("%Y-%m-%d")
        self.db_version = self.all_document_types_table.version
        # Row counts are expensive for remote tables; cache once at startup so
        # request handlers do not block on a full table scan.
        self.row_count = self.all_document_types_table.count_rows()
        self._occurrence_types: list[str] | None = None
        # Keep rich table for interactive CLI, but also log structured info
        logger.info(
            "Searcher config: uri=%s table=%s version=%s last_updated=%s rows=%d columns=%s",
            db_uri,
            table_name,
            self.all_document_types_table.version,
            self.last_updated,
            self.row_count,
            ", ".join(self.all_document_types_table.schema.names),
        )
        searcher_config = table.Table(title="🔍 Searcher Config", show_header=True)
        searcher_config.add_column("Name")
        searcher_config.add_column("Value")
        searcher_config.add_row("Database URI", db_uri)
        searcher_config.add_row("Table Name", table_name)
        searcher_config.add_row(
            "Table Version",
            str(self.all_document_types_table.version),
        )
        searcher_config.add_row("Last updated", self.last_updated)
        searcher_config.add_row(
            "Table Size",
            f"{self.row_count} rows",
        )
        searcher_config.add_row(
            "Columns",
            ", ".join(self.all_document_types_table.schema.names),
        )
        rich_print(searcher_config)

        if "agency" not in self.all_document_types_table.schema.names:
            logger.error(
                "agency column not found in table '%s' schema: %s",
                table_name,
                self.all_document_types_table.schema.names,
            )
            msg = "agency column not found in table"
            raise ValueError(msg)

    def get_occurrence_types(self) -> list[str]:
        """Return the sorted occurrence types available for filtering.

        Variants differing only by case or surrounding whitespace are merged,
        keeping the most common trimmed label. The distinct set is cached after
        the first call because UI filter options are requested separately from
        the search itself.

        Returns:
            list[str]: Sorted occurrence type labels.
        """
        if self._occurrence_types is None:
            results = (
                self.all_document_types_table
                .search()
                .select(["occurrence_type"])
                .limit(self.row_count)
                .to_pandas()
            )
            raw_values = results["occurrence_type"].dropna().astype(str).str.strip()
            counts = raw_values[raw_values != ""].value_counts()
            canonical: dict[str, tuple[str, int]] = {}
            for value, count in counts.items():
                key = value.casefold()
                current = canonical.get(key)
                if current is None or count > current[1]:
                    canonical[key] = (value, int(count))
            self._occurrence_types = [canonical[key][0] for key in sorted(canonical)]
        return list(self._occurrence_types)

    @staticmethod
    def _in_list(column: str, values: list[str]) -> str | None:
        """Build an IN clause for a non-empty list of values.

        Args:
            column: Column name.
            values: Values to include.

        Returns:
            str | None: Clause, or None when there are no values.
        """
        if not values:
            return None
        quoted = ", ".join(_sql_string(value) for value in values)
        return f"{column} in ({quoted})"

    @staticmethod
    def _in_or_eq(column: str, values: list[str] | None) -> str | None:
        """Build an equality or IN clause for optional values.

        Args:
            column: Column name.
            values: Optional values.

        Returns:
            str | None: Clause, or None when there are no values.
        """
        if not values:
            return None
        if len(values) == 1:
            return f"{column} = {_sql_string(values[0])}"
        return Searcher._in_list(column, values)

    @staticmethod
    def _occurrence_type_clause(values: list[str] | None) -> str | None:
        """Build a case- and whitespace-insensitive occurrence type clause.

        Args:
            values: Occurrence type labels to include.

        Returns:
            str | None: Clause, or None when there are no non-empty values.
        """
        if not values:
            return None
        normalised = sorted({
            value.strip().casefold()
            for value in values
            if isinstance(value, str) and value.strip()
        })
        if not normalised:
            return None
        quoted = ", ".join(_sql_string(value) for value in normalised)
        return f"lower(trim(occurrence_type)) in ({quoted})"

    @staticmethod
    def _range_clause(
        column: str,
        bounds: tuple[int, int] | list[int] | None,
    ) -> str | None:
        """Build an inclusive range clause, treating -1 as unbounded.

        Args:
            column: Numeric column name.
            bounds: Optional [start, end] bounds.

        Returns:
            str | None: Clause, or None when no range is supplied.
        """
        if not bounds:
            return None
        lower = int(bounds[0])
        upper = int(bounds[1])
        if upper == -1:
            return f"{column} >= {lower}"
        return f"{column} >= {lower} and {column} <= {upper}"

    @staticmethod
    def _metadata_filter_clause(metadata_filter: str | None) -> str | None:
        """Build the metadata_json text filter used by LanceDB.

        Args:
            metadata_filter: Free text or ``key=value`` filter.

        Returns:
            str | None: Clause, or None when no filter is supplied.
        """
        if not metadata_filter:
            return None
        if "=" in metadata_filter:
            key_path, value = metadata_filter.split("=", 1)
            key_name = key_path.strip().rsplit(".", 1)[-1]
            pattern = f'%"{key_name}"%: "{value.strip()}"%'
        else:
            pattern = f"%{metadata_filter.strip()}%"
        return f"metadata_json like {_sql_string(pattern)}"

    @staticmethod
    def __get_where_statement(  # noqa: PLR0913, PLR0917
        year_range: tuple[int, int],
        document_type: list[str],
        modes: list[str],
        agencies: list[str],
        location: str | None = None,
        occurrence_type: list[str] | None = None,
        fatalities_range: tuple[int, int] | None = None,
        injuries_range: tuple[int, int] | None = None,
        metadata_filter: str | None = None,
        report_ids: list[str] | None = None,
        agency_ids: list[str] | None = None,
    ) -> str:
        r"""Generate the where statement of the query.

        Parameters:
            year_range: Year range for the search
            document_type: Document types to include
            modes: Modes to include
            agencies: Investigation agencies to include
            location: Location text filter
            occurrence_type: Occurrence/event types to include
            fatalities_range: Fatalities count range
            injuries_range: Injuries count range
            metadata_filter: Dot-path or free-text filter on metadata_json column
                (e.g. "aircraft.0.type_of_engines=piston" or "Helicopter")
            report_ids: Filter by specific report IDs (e.g. ["ATSB_a_2000_648"])
            agency_ids: Filter by specific agency IDs (e.g. ["AO-2000-003", "200002648"])

        Returns:
            str: Where clause as text.
        """
        clauses = [
            Searcher._range_clause("year", year_range),
            Searcher._in_list("document_type", document_type),
            Searcher._in_or_eq("mode", modes),
            Searcher._in_or_eq("agency", agencies),
            (f"location like {_sql_string(f'%{location}%')}" if location else None),
            Searcher._occurrence_type_clause(occurrence_type),
            Searcher._range_clause("fatalities", fatalities_range),
            Searcher._range_clause("injuries", injuries_range),
            Searcher._metadata_filter_clause(metadata_filter),
            Searcher._in_or_eq("report_id", report_ids),
            Searcher._in_or_eq("agency_id", agency_ids),
        ]
        return " AND ".join(clause for clause in clauses if clause)

    @staticmethod
    def __print_search_query(
        query: str,
        final_query: str | list[float] | None,
        where_statement: str,
    ):
        """Log and print search query.

        Parameters:
            query (str): Query text.
            final_query (str | list[float] | None): Final query as str or vector.
            where_statement (str): Where clause as text.

        """
        # Structured log for production
        query_preview = (
            final_query
            if isinstance(final_query, str)
            else f"vector({query[:80]!r})"
            if final_query
            else "None"
        )
        logger.debug(
            "Search query: query=%r final_query=%r filters=%r",
            query,
            query_preview,
            where_statement or "<none>",
        )
        # Keep rich table for local dev visibility
        query_table = table.Table(
            title="🔍 Conducting search with 🔍",
            show_header=True,
            title_style="bold blue",
        )
        query_table.add_column("Parameter")
        query_table.add_column("Value")
        if final_query is None:
            query_table.add_row("Query", "None")
        else:
            query_table.add_row(
                "Query",
                final_query
                if isinstance(final_query, str)
                else "vector embeddings of " + query,
            )
        if where_statement:
            query_table.add_row("Filters", where_statement)
        if logger.isEnabledFor(logging.DEBUG):
            rich_print(query_table)

    def knowledge_search(  # noqa: C901, PLR0912
        self,
        params: SearchParams,
        limit: int = 150,
        relevance: float = 0,
        username: str | None = None,
        *,
        include_plots: bool = True,
    ) -> tuple[pd.DataFrame, dict, list | None]:
        """Run query.

        Parameters:
            params (SearchParams): Search parameters.
            limit (int): Maximum number of results to return. Defaults to 150.
            relevance (float): Relevance criteria. Defaults to 0.
            username (str | None): Active user for log correlation.
            include_plots (bool): Generate Plotly summary figures. Defaults to
                True; programmatic callers that discard the plots can disable it.

        Returns:
            results (DataFrame): Results as a Pandas DataFrame.
            info (dict): Additional info.
            plots: Plots to display.

        Raises:
            ValueError: If incorrect search type.

        """
        token = _current_user.set(username) if username else None
        search_start = time.perf_counter()
        logger.info(
            "knowledge_search called: user=%s query=%r search_type=%r limit=%d",
            username or "<none>",
            params.query,
            params.search_type,
            limit,
        )
        info: dict = {"info_message": ""}
        if "TSB" in params.agencies and "summary" in params.document_type:
            info["info_message"] += (
                "Summaries are only available for ATSB and TAIC reports, not TSB reports.\n"
            )

        where_statement = self.__get_where_statement(
            year_range=params.year_range,
            document_type=params.document_type,
            modes=params.modes,
            agencies=params.agencies,
            location=params.location,
            occurrence_type=params.occurrence_type,
            fatalities_range=params.fatalities_range,
            injuries_range=params.injuries_range,
            metadata_filter=params.metadata_filter,
            report_ids=params.report_ids,
            agency_ids=params.agency_ids,
        )

        final_query: list[float] | str | None = None
        if not params.query or params.query is None:
            final_query = None
            params = params.replace(search_type=None)
        elif params.search_type in {"fts", "vector"}:
            final_query = params.query
        else:
            if token:
                _current_user.reset(token)
            msg = f"type must be 'fts' or 'vector' not {params.search_type}"
            raise ValueError(msg)

        try:  # noqa: PLW0717
            search = self.all_document_types_table.search(
                final_query,
                query_type=params.search_type,
            )
            if params.search_type == "vector":
                search = search.metric("cosine")
            results = (
                search.where(where_statement, prefilter=True).limit(limit).to_pandas()
            ).drop(columns=["vector"])

            info["total_results"] = len(results)
            if final_query is not None:
                if "_distance" in results.columns:
                    results["_distance"] = 1 - results["_distance"]
                results = results.rename(
                    columns={
                        "_relevance_score": "relevance",
                        "_score": "relevance",
                        "_distance": "relevance",
                    },
                )
                results = results.sort_values(
                    by=["relevance"],
                    ascending=False,
                ).reset_index(drop=True)
                cols = ["relevance"] + [c for c in results.columns if c != "relevance"]
                results = results[cols]
                if relevance > 0:
                    results = results[results["relevance"] >= relevance]

            info["relevant_results"] = len(results)

            results["mode"] = results["mode"].apply(
                lambda x: MODE_LABELS.get(str(x).strip(), str(x)),
            )

            plots = _build_plots(results) if include_plots else {}

        except Exception:
            logger.exception(
                "knowledge_search failed user=%s query=%r",
                username or "<none>",
                params.query,
            )
            if token:
                _current_user.reset(token)
            raise

        total_elapsed = time.perf_counter() - search_start
        info["search_duration_seconds"] = round(total_elapsed, 2)
        logger.info(
            "knowledge_search results: query=%r total=%d relevant=%d elapsed=%.2fs user=%s",
            params.query,
            info["total_results"],
            info["relevant_results"],
            total_elapsed,
            username or "<none>",
        )
        if total_elapsed > 20:  # noqa: PLR2004
            logger.warning(
                "Slow knowledge_search: %.2fs user=%s query=%r",
                total_elapsed,
                username or "<none>",
                params.query,
            )

        if token:
            _current_user.reset(token)
        return results, info, plots

    def knowledge_search_report_text(
        self,
        params: SearchParams,
        limit: int = 50,
        username: str | None = None,
    ) -> tuple[pd.DataFrame, dict]:
        """Search the report_text table using FTS.

        Parameters:
            params: Search parameters.
            limit: Maximum number of results. Defaults to 50.
            username (str | None): Active user for log correlation.

        Returns:
            results: Results as a Pandas DataFrame.
            info: Additional info dict.

        Raises:
            ValueError: If report_text table is not available.
        """
        if self.report_text_table is None:
            logger.error(
                "report_text table not available for user=%s query=%r",
                username or "<none>",
                params.query,
            )
            msg = "report_text table is not available"
            raise ValueError(msg)

        where_statement = self.__get_where_statement(
            year_range=params.year_range,
            document_type=params.document_type,
            modes=params.modes,
            agencies=params.agencies,
            location=params.location,
            occurrence_type=params.occurrence_type,
            fatalities_range=params.fatalities_range,
            injuries_range=params.injuries_range,
            metadata_filter=params.metadata_filter,
            report_ids=params.report_ids,
            agency_ids=params.agency_ids,
        )

        self.__print_search_query(params.query, params.query, where_statement)
        search_start = time.perf_counter()
        logger.debug(
            "report_text search started: query=%r limit=%d filters=%r user=%s",
            params.query,
            limit,
            where_statement or "<none>",
            username or "<none>",
        )

        try:
            search = self.report_text_table.search(
                params.query,
                query_type="fts",
            )

            if where_statement:
                results = (
                    search
                    .where(where_statement, prefilter=True)
                    .limit(limit)
                    .to_pandas()
                )
            else:
                results = search.limit(limit).to_pandas()
        except Exception:
            logger.error(  # noqa: TRY400
                "report_text search FAILED: query=%r limit=%d filters=%r user=%s",
                params.query,
                limit,
                where_statement,
                username or "<none>",
            )
            raise

        if "_score" in results.columns:
            results = results.rename(columns={"_score": "relevance"})
            results = results.sort_values(by=["relevance"], ascending=False)
            results = results.reset_index(drop=True)

        elapsed = time.perf_counter() - search_start
        logger.debug(
            "report_text search completed in %.2fs: query=%r rows=%d user=%s",
            elapsed,
            params.query,
            len(results),
            username or "<none>",
        )
        if elapsed > 10:  # noqa: PLR2004
            logger.warning(
                "Slow report_text search: %.2fs query=%r rows=%d user=%s",
                elapsed,
                params.query,
                len(results),
                username or "<none>",
            )

        info = {"total_results": len(results)}

        return results, info

    def read_report(
        self,
        report_id: str | None = None,
        agency_id: str | None = None,
        username: str | None = None,
    ) -> str | None:
        r"""Retrieve the full text of a report from the report_text table.

        Parameters:
            report_id: The report ID to look up (e.g. \"ATSB_a_2000_648\").
            agency_id: The agency's own ID to look up (e.g. \"AO-2000-003\").
            username (str | None): Active user for log correlation.

        Returns:
            The full document text, or None if not found.
        """  # noqa: DOC501
        if self.report_text_table is None:
            logger.error(
                "read_report table not available for user=%s",
                username or "<none>",
            )
            msg = "report_text table is not available"
            raise ValueError(msg)

        if not report_id and not agency_id:
            logger.warning(
                "read_report missing identifier for user=%s",
                username or "<none>",
            )
            msg = "Either report_id or agency_id must be provided"
            raise ValueError(msg)

        if report_id:
            filter_expr = f"report_id = {_sql_string(report_id)}"
            identifier = report_id
        else:
            filter_expr = f"agency_id = {_sql_string(agency_id)}"
            identifier = agency_id

        try:
            results = (
                self.report_text_table.search().where(filter_expr).limit(1).to_pandas()
            )
        except Exception:
            logger.exception(
                "read_report FAILED for %s=%r user=%s",
                "report_id" if report_id else "agency_id",
                identifier,
                username or "<none>",
            )
            raise

        if results.empty:
            logger.warning(
                "No report found with %r user=%s",
                identifier,
                username or "<none>",
            )
            return None

        row = results.iloc[0]
        found_id = row.get("report_id", identifier)
        logger.info(
            "Found report %s with %d characters (requested %r) user=%s",
            found_id,
            len(row["document"]),
            identifier,
            username or "<none>",
        )
        return row["document"]


class GraphMaker:
    """Supports the display of graphs summaries of search queries."""

    def __init__(self, context):
        """Constructor."""
        self.context = context

    @staticmethod
    def add_visual_layout(fig: go.Figure) -> go.Figure:
        """Plot a graph.

        Returns:
            The generated graph.
        """
        fig = fig.update_layout(width=310)

        # If fig a pie chart
        if fig.data[0].type == "pie":
            fig.update_traces(
                textposition="inside",
                textinfo="percent+label",
                insidetextorientation="radial",
            )

            # Remove legend
            fig.update_layout(showlegend=False)

        return fig

    def get_document_type_pie_chart(self) -> go.Figure:
        """Plot pie chart for 'document type'.

        Returns:
            A pie chart graph.
        """
        context_df = self.context["document_type"].value_counts().reset_index()
        context_df.columns = ["document_type", "count"]
        fig = px.pie(
            context_df,
            values="count",
            names="document_type",
            title="Document type distribution",
        )

        return self.add_visual_layout(fig)

    def get_mode_pie_chart(self) -> go.Figure:
        """Plot pie chart for 'mode'.

        Returns:
            A pie chart graph.
        """
        context_df = self.context["mode"].value_counts().reset_index()
        context_df.columns = ["mode", "count"]
        fig = px.pie(
            context_df,
            values="count",
            names="mode",
            title="Mode distribution",
        )

        return self.add_visual_layout(fig)

    def get_year_histogram(self) -> go.Figure:
        """Plot histogram per 'year'.

        Returns:
            An histogram.
        """
        context_df = self.context
        fig = px.histogram(
            context_df,
            x="year",
            title="Year distributions",
        )
        return self.add_visual_layout(fig)

    def get_most_common_event_types(self) -> go.Figure:
        """Plot pie chart for most common event types.

        Returns:
            A pie chart graph.
        """
        context_df = self.context
        type_counts = context_df.groupby("occurrence_type")["document"].count()

        top_5_types = type_counts.nlargest(5).reset_index()

        others_count = type_counts[
            ~type_counts.index.isin(top_5_types["occurrence_type"])
        ].sum()

        combined_df = pd.concat(
            [
                top_5_types,
                pd.DataFrame(
                    [["Others", others_count]],
                    columns=["occurrence_type", "document"],
                ),
            ],
            ignore_index=True,
        )

        combined_df.columns = ["Event type", "Count"]

        fig = px.pie(
            combined_df,
            values="Count",
            names="Event type",
            title="Top 5 most common event types",
        )

        return self.add_visual_layout(fig)

    def get_agency_pie_chart(self) -> go.Figure:
        """Plot pie chart for 'agency'.

        Returns:
            A pie chart graph.
        """
        context_df = self.context["agency"].value_counts().reset_index()
        context_df.columns = ["agency", "count"]
        fig = px.pie(
            context_df,
            values="count",
            names="agency",
            title="Agency distribution",
        )

        return self.add_visual_layout(fig)


def _build_plots(results: pd.DataFrame) -> dict[str, go.Figure]:
    """Build the summary figures shown under a knowledge search.

    Parameters:
        results: Search result rows.

    Returns:
        dict[str, go.Figure]: One figure per summary dimension.
    """
    maker = GraphMaker(results)
    return {
        "document_type": maker.get_document_type_pie_chart(),
        "mode": maker.get_mode_pie_chart(),
        "year": maker.get_year_histogram(),
        "event_type": maker.get_most_common_event_types(),
        "agency": maker.get_agency_pie_chart(),
    }
