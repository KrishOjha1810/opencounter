"""The owner's operations: purchase orders to suppliers, dispatch and
delivery, returns and damage, the evening summary, and expiry batches.

Each part keeps its own tables (app/ops/schema.py) and talks to the rest of
OpenCounter through small hooks: app/orders/owner.py and
app/orders/service.py call app/ops/routes.py first, and app/main.py mounts
app/ops/api.py and runs the summary clock."""
