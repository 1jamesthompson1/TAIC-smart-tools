"""Aggregation logic for the assistant's ``analyze_results`` tool."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

import pandas as pd


class AnalysisError(ValueError):
    """Raised when an analysis operation is invalid or cannot be completed."""


class ResultAnalysis:
    """Calculate simple statistics over a search-result frame."""

    def __init__(self, frame: pd.DataFrame, *, document_excluded: bool = False):
        """Store the frame to analyse.

        Args:
            frame: Search-result rows.
            document_excluded: Whether the document text column was removed.
        """
        self.frame = frame
        self.document_excluded = document_excluded

    def run(self, params: dict[str, Any]) -> dict[str, Any]:
        """Calculate one aggregation from validated tool parameters.

        Args:
            params: Aggregation parameters (``fn``, ``column``, ``by``, etc.).

        Returns:
            dict[str, Any]: Scalar or grouped aggregation result.
        """
        fn = self._require_fn(params)
        by = params.get("by")
        by = [] if by is None else self._require_columns(by)
        if not by and "limit" in params:
            raise AnalysisError("`limit` only applies when `by` is provided.")

        filtered = self._dedupe(
            self._apply_filters(params.get("filters")),
            params.get("distinct_by"),
        )
        if fn == "size":
            if params.get("column") is not None:
                raise AnalysisError("`column` is not used when fn='size'.")
            column = None
        else:
            column = self._require_column(params.get("column"))

        try:
            if by:
                return self._group_result(filtered, by, fn, column, params)
            return self._scalar_result(filtered, fn, column, params)
        except AnalysisError:
            raise
        except (TypeError, ValueError, AttributeError) as exc:
            label = f" for column '{column}'" if column else ""
            raise AnalysisError(
                f"Calculation '{fn}'{label} failed: {exc}",
            ) from exc

    @staticmethod
    def _scalar_result(
        filtered: pd.DataFrame,
        fn: str,
        column: str | None,
        params: dict[str, Any],
    ) -> dict[str, Any]:
        """Build a single-value aggregation result."""
        value = len(filtered) if fn == "size" else getattr(filtered[column], fn)()
        return {
            "fn": fn,
            "column": column,
            "value": ResultAnalysis._jsonable(
                ResultAnalysis._round(value, params.get("round")),
            ),
            "matched_rows": len(filtered),
        }

    @staticmethod
    def _group_result(
        filtered: pd.DataFrame,
        by: list[str],
        fn: str,
        column: str | None,
        params: dict[str, Any],
    ) -> dict[str, Any]:
        """Build a grouped aggregation result."""
        if fn == "size":
            values = filtered.groupby(by, dropna=True).size()
        else:
            values = getattr(filtered.groupby(by, dropna=True)[column], fn)()

        limit = ResultAnalysis._get_limit(params)
        table = values.reset_index(name="value")
        rows = [
            {str(key): ResultAnalysis._jsonable(value) for key, value in record.items()}
            for record in table.head(limit).to_dict(orient="records")
        ]
        for row in rows:
            row["value"] = ResultAnalysis._jsonable(
                ResultAnalysis._round(row["value"], params.get("round")),
            )

        return {
            "by": by,
            "fn": fn,
            "column": column,
            "matched_rows": len(filtered),
            "groups": len(table),
            "truncated": len(table) > limit,
            "rows": rows,
        }

    def _apply_filters(self, filters: Any) -> pd.DataFrame:
        """Apply user filters to the result frame."""
        if filters is None:
            return self.frame
        if not isinstance(filters, dict):
            raise AnalysisError("`filters` must be an object of column -> condition.")
        frame = self.frame
        for column, condition in filters.items():
            if column == "document" and "document" not in frame.columns:
                if self.document_excluded:
                    raise AnalysisError(
                        "**Cannot filter on `document` because this search used "
                        "`exclude_document=true`.** Re-run the search with "
                        "`exclude_document=false`, then call analyze_results again.",
                    )
                raise AnalysisError(
                    "**Cannot filter on `document` because these search results "
                    "do not contain the document text.** Re-run the search with "
                    "document text included, then call analyze_results again.",
                )
            column_name = self._require_column(column)
            if isinstance(condition, dict):
                if not condition:
                    raise AnalysisError(f"Filter for '{column}' is empty.")
                for operator, value in condition.items():
                    mask = self._filter_mask(
                        frame[column_name],
                        column_name,
                        operator,
                        value,
                    )
                    frame = frame[mask]
            elif isinstance(condition, list):
                frame = frame[frame[column_name].isin(condition)]
            else:
                frame = frame[frame[column_name] == condition]
        return frame

    @staticmethod
    def _filter_mask(  # noqa: C901, PLR0912
        series: pd.Series,
        column: str,
        operator: str,
        value: Any,
    ) -> pd.Series:
        """Build one comparison mask for a filter operator."""
        try:  # noqa: PLW0717
            match operator:
                case "==":
                    mask = series.eq(value)
                case "!=":
                    mask = series.ne(value)
                case ">":
                    mask = series.gt(value)
                case ">=":
                    mask = series.ge(value)
                case "<":
                    mask = series.lt(value)
                case "<=":
                    mask = series.le(value)
                case _:
                    mask = None
        except TypeError as exc:
            raise AnalysisError(
                f"Filter '{column} {operator} {value!r}' failed: {exc}",
            ) from exc
        if mask is not None:
            return mask.fillna(value=False)

        if operator == "contains":
            if not isinstance(value, str):
                raise AnalysisError(
                    f"Filter op 'contains' requires a string value, got {type(value).__name__}.",
                )
            return (
                series
                .astype("string")
                .str.contains(value, case=False, na=False, regex=False)
                .fillna(value=False)
            )
        if operator in {"in", "not_in"}:
            if not isinstance(value, list):
                raise AnalysisError(
                    f"Filter op '{operator}' requires a list value.",
                )
            mask = series.isin(value)
            return ~mask if operator == "not_in" else mask

        raise AnalysisError(
            f"Unknown filter operator '{operator}'. "
            "Use ==, !=, >, >=, <, <=, in, not_in, or contains.",
        )

    def _dedupe(self, frame: pd.DataFrame, column: Any) -> pd.DataFrame:
        """Drop duplicate rows on a column when requested."""
        if column is None:
            return frame
        column = self._require_column(column)
        return frame.drop_duplicates(subset=[column])

    @staticmethod
    def _require_fn(params: dict[str, Any]) -> str:
        """Validate and return the aggregation function."""
        fn = params.get("fn")
        if not isinstance(fn, str) or not fn:
            raise AnalysisError(
                "`fn` is required. Use one of: size, count, nunique, sum, mean, "
                "median, min, max, or std.",
            )
        return fn

    def _require_column(self, column: Any) -> str:
        """Validate and return a column name present in the frame."""
        if not isinstance(column, str) or not column:
            raise AnalysisError("`column` must be a non-empty string.")
        if column not in self.frame.columns:
            available = ", ".join(str(name) for name in self.frame.columns)
            raise AnalysisError(
                f"Unknown column '{column}'. Available columns: {available}",
            )
        return column

    def _require_columns(self, columns: Any) -> list[str]:
        """Validate and return a list of group-by columns."""
        if not isinstance(columns, list) or not columns:
            raise AnalysisError("`by` must be a non-empty list of column names.")
        return [self._require_column(column) for column in columns]

    @staticmethod
    def _get_limit(params: dict[str, Any]) -> int:
        """Validate and return the grouped-row limit."""
        value = params.get("limit", 50)
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise AnalysisError("`limit` must be a positive integer.")
        if value > 200:  # noqa: PLR2004
            raise AnalysisError("`limit` cannot exceed 200.")
        return value

    @staticmethod
    def _round(value: Any, digits: Any) -> Any:
        """Round a numeric result when requested."""
        if digits is None:
            return value
        if (
            isinstance(digits, bool)
            or not isinstance(digits, int)
            or not 0 <= digits <= 6  # noqa: PLR2004
        ):
            raise AnalysisError("`round` must be an integer between 0 and 6.")
        try:
            numeric = float(value)
        except (TypeError, ValueError) as exc:
            raise AnalysisError(
                f"`round` requires a numeric result, got {type(value).__name__}.",
            ) from exc
        return round(numeric, digits)

    @staticmethod
    def _jsonable(value: Any) -> Any:
        """Convert a pandas/numpy scalar into a JSON-compatible value."""
        if value is None or value is pd.NA or value is pd.NaT:
            return None
        if isinstance(value, float) and pd.isna(value):
            return None
        if isinstance(value, (str, bool, int, float)):
            return value
        if isinstance(value, (datetime, date)):
            return value.isoformat()
        if hasattr(value, "item"):
            return ResultAnalysis._jsonable(value.item())
        raise AnalysisError(
            f"Cannot serialize a result value of type {type(value).__name__}.",
        )
