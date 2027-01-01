# Delivery event ingest failed or is missing

## Symptoms
Events were not loaded for a partition day. The depots sent events, and operations reporting has none or too few of them.

## How to tell the cases apart
No job recorded for the day: the load never started, so check the scheduler. A failed job with no later success: the load failed, so read that job's log. A successful job but no rows in reporting: the partition went missing after the load.

## What to check before reloading
Confirm that event landing still holds the partition day. Replay the whole partition, because a delivery's dispatched and delivered events must stay together.
