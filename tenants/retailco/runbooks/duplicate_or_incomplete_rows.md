# Duplicate or incomplete order rows

## Duplicate rows
The same order ID appears more than once, so revenue is too high. This usually follows a second successful run for the same day. Compare loaded rows with distinct order IDs, then find the run that wrote the extra rows.

## Rows missing a required value
Orders are loaded but the amount is empty, so revenue is too low. Compare the field names in the landing table with the names the loader expects. A renamed field is a common reason.
