# ShopLite functional HTTP lane (r7)

Run `python3 test_contracts.py` with the isolated ShopLite stack started, including the worker. It exercises real HTTP, SQLite-backed identity/catalog, and event-driven checkout/cancellation. It assumes fresh disposable data and no concurrent test mutating seed stock. Override USERS_URL, CATALOG_URL, ORDERS_URL and R7_EVENT_TIMEOUT. `--lane services` explicitly runs only the four independent Users/Catalog cases and is not full-stack proof. The lane uses Python standard library only and starts no shared services.

