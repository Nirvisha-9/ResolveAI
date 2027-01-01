-- Written in the same transaction as the repair, so an action is applied at most once.
INSERT INTO retailco.resolveai_repairs (action_id, applied_at)
VALUES (:action_id, :loaded_at)
ON CONFLICT (action_id) DO NOTHING
RETURNING repair_no
