# Nightly order load failed or is missing

## Symptoms
Rows were not loaded for a day. The source sent orders, and reporting has none or too few of them.

## How to tell the cases apart
No run recorded for the day: the load never started, so check the scheduler. A failed run with no later success: the load failed, so read that run's log. A successful run but no rows in reporting: the day went missing after the load, so check partition and retention jobs.

## What to check before reloading
Confirm that the landing table still holds the day's orders. Confirm that no run is in progress. Reload the whole day, never part of it.
