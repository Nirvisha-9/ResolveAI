# Duplicate or incomplete delivery events

## Duplicate rows
The same event key appears more than once. Dispatched volume is too high, but the completion rate barely moves, because both of its parts are duplicated. Look for a second successful job for the same partition day.

## Rows missing a required value
Events are loaded but the event type is empty, so both metrics are too low or unstable. Compare the field names in event landing with the names the loader expects. A renamed field is a common reason.
