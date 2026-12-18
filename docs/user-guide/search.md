# Knowledge Search

Knowledge Search queries the report database directly. Use it when you want
the underlying rows rather than an AI-written answer.

## Running a search

1. Enter a query.
2. Adjust the filters if needed.
3. Optionally check **Entire reports** to collapse matching snippets into one row per report, with a **Matched** column showing which document types matched.
4. Click **Search**.
5. Sort the result table, hide columns, or refine the results.

## Query types

- **Normal query** searches by meaning (semantic/vector search).
- **"Quoted query"** searches for the exact text. For example,
  `"fuel starvation"` returns rows containing that phrase.

Leave the query empty to use filters only.

## Filters

- **Document type**: safety issues, safety recommendations, report sections,
  or report summaries.
- **Agency**: TAIC, ATSB, or TSB.
- **Year range**: occurrence years.
- **Transport mode**: aviation, rail, or maritime.
- **Location**: text match against the standardised location, such as a city
  or country.
- **Occurrence type**: occurrence/event type, such as `Derailment` or
  `Engine failure or malfunction`. Matching ignores case and surrounding
  whitespace. Pick from the suggestions or enter multiple values separated by
  commas.
- **Fatalities min / max**: inclusive bounds on the number of fatalities.
  Leave either blank for no bound.
- **Relevance**: the default is `0.2`. Lower it to get more results, or raise it
  for fewer, stronger matches. Small changes such as `0.05` can make a
  noticeable difference.

## Working with results

- Click a column header to sort.
- Use **Columns** to choose which fields are visible.
- Use the post-search filter above the table to narrow the returned rows.
- Open **Results graph** to see distributions by year, mode, agency, and
  document type.
- Use **Export** to download the results as an Excel workbook.

## Tips

- Prefer a descriptive phrase over a single word.
- Try a different phrasing if the first results are weak.
- Combine a query with filters when you already know the agency, mode, or
  period.
- If you get too many irrelevant rows, raise the relevance threshold.

## Limitations

- Results are limited to the documents in the database.
- Very recent reports may not be indexed yet.
- Relevance is relative to the query, not a universal quality score.
