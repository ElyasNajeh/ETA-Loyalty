import asyncio
import json
import os
from contextlib import AsyncExitStack
from contextvars import ContextVar
from math import ceil
from statistics import median
from time import perf_counter
from uuid import uuid4

import pytest
from httpx import Response
from sqlalchemy import event, text

from app.features.authorization.registry import RoleName
from app.features.users.model import EMPLOYEE_ROLE
from app.features.wallet.worker import _claim_jobs

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
ROOT = "/api/v1"


async def seed(
    factory, merchant, administrator, sample_hash, customers_per_merchant=1000
):
    statements = (
        """INSERT INTO merchants (id, name, slug, business_type)
           SELECT gen_random_uuid(), 'Bench Merchant '||i, 'bench-'||i, 'Retail' FROM generate_series(1,9) i""",
        """CREATE TEMP TABLE bench_merchants ON COMMIT DROP AS SELECT id,
           row_number() OVER (ORDER BY (id = :primary) DESC, slug) n FROM merchants""",
        """INSERT INTO branches (id,merchant_id,name,address,is_active)
           SELECT gen_random_uuid(),m.id,'Scale Branch '||b,'Fixture Address',b<>5
           FROM bench_merchants m JOIN LATERAL generate_series(CASE WHEN m.n=1 THEN 3 ELSE 1 END,5) b ON true""",
        """CREATE TEMP TABLE bench_branches ON COMMIT DROP AS SELECT m.n shop,b.id,b.merchant_id,
           row_number() OVER (PARTITION BY m.n ORDER BY b.name,b.id) n FROM bench_merchants m JOIN branches b ON b.merchant_id=m.id""",
        """INSERT INTO users (id,merchant_id,branch_id,role_id,username,email,full_name,password_hash,is_active)
           SELECT gen_random_uuid(),b.merchant_id,b.id,:employee_role,'bench-'||b.shop||'-'||b.n||'-'||u,
           'bench-'||b.shop||'-'||b.n||'-'||u||'@example.com','Performance Employee '||b.n||'-'||u,:hash,u<>6
           FROM bench_branches b CROSS JOIN generate_series(1,6) u""",
        """CREATE TEMP TABLE bench_actors ON COMMIT DROP AS SELECT u.id,u.branch_id,
           row_number() OVER (PARTITION BY u.branch_id ORDER BY u.username) n FROM users u WHERE username LIKE 'bench-%'""",
        """INSERT INTO customers (id,merchant_id,registration_branch_id,full_name,phone,is_active,created_at)
           SELECT gen_random_uuid(),b.merchant_id,b.id,'Performance Member '||c,'+1202'||lpad((b.shop*1000+c)::text,7,'0'),
                  c%19<>0,statement_timestamp()-((c*13)%800)*interval '1 day'
           FROM bench_branches b CROSS JOIN generate_series(1,:customers_per_merchant) c WHERE b.n=(c-1)%5+1""",
        """CREATE TEMP TABLE bench_customers ON COMMIT DROP AS SELECT c.id,m.n shop,c.merchant_id,
           row_number() OVER (PARTITION BY c.merchant_id ORDER BY c.phone) n
           FROM customers c JOIN bench_merchants m ON m.id=c.merchant_id""",
        """INSERT INTO loyalty_transactions (id,merchant_id,branch_id,customer_id,actor_user_id,transaction_type,
            purchase_amount,currency,points_delta,balance_before,balance_after,settings_snapshot,idempotency_key,request_hash,created_at)
           SELECT gen_random_uuid(),m.id,b.id,c.id,u.id,'EARN',CASE WHEN x%7<>0 THEN 1+x%499 END,
               CASE WHEN x%3=0 THEN 'USD' ELSE 'ILS' END,0,0,0,
               jsonb_build_object('earning_mode','PURCHASE_BASED','purchase_amount_per_rule','10',
                   'points_per_rule',1,'rounding_mode','FLOOR','currency',CASE WHEN x%3=0 THEN 'USD' ELSE 'ILS' END,
                   'minimum_purchase_amount','0','maximum_points_per_transaction',NULL,'version',1),
               gen_random_uuid(),repeat('a',64),
               statement_timestamp()-(x*17%630)*interval '1 day'-(x*13%86400)*interval '1 second'
           FROM bench_merchants m JOIN LATERAL generate_series(1,CASE WHEN m.n=1 THEN 65000 ELSE 5500 END) x ON true
           JOIN bench_customers c ON c.shop=m.n AND c.n=(x-1)%:customers_per_merchant+1
           JOIN bench_branches b ON b.shop=m.n AND b.n=(x/71)%5+1
           JOIN bench_actors u ON u.branch_id=b.id AND u.n=(x/13)%6+1""",
        """INSERT INTO loyalty_transactions (id,merchant_id,branch_id,customer_id,actor_user_id,transaction_type,
           purchase_amount,currency,points_delta,balance_before,balance_after,settings_snapshot,idempotency_key,request_hash,
           reversed_transaction_id,reversal_reason,created_at)
           SELECT gen_random_uuid(),merchant_id,branch_id,customer_id,actor_user_id,'REVERSAL',purchase_amount,currency,
              0,0,0,settings_snapshot,gen_random_uuid(),repeat('b',64),id,'Benchmark correction', created_at + interval '1 minute'
           FROM loyalty_transactions WHERE created_at < statement_timestamp()-interval '1 day' ORDER BY id LIMIT 400""",
        """INSERT INTO loyalty_transaction_allocations (merchant_id,transaction_id,branch_id,points_delta)
           SELECT merchant_id,id,branch_id,0 FROM loyalty_transactions""",
        """INSERT INTO apple_wallet_passes (id,merchant_id,customer_id,serial_number,authentication_token)
           SELECT gen_random_uuid(),merchant_id,id,replace(id::text,'-',''),'synthetic-fixture' FROM bench_customers WHERE n%10=0""",
        """INSERT INTO google_wallet_classes (id,merchant_id,class_id)
           SELECT gen_random_uuid(),id,'12.class-'||replace(id::text,'-','') FROM bench_merchants""",
        """INSERT INTO google_wallet_objects (id,merchant_id,customer_id,object_id,synced_tag,has_users,class_ref)
           SELECT gen_random_uuid(),c.merchant_id,c.id,'12.object-'||replace(c.id::text,'-',''),
             CASE WHEN n%40=0 THEN 1 END,CASE WHEN n%80=0 THEN true END,w.id
           FROM bench_customers c JOIN google_wallet_classes w ON w.merchant_id=c.merchant_id WHERE n%20=0""",
        """INSERT INTO wallet_update_jobs (id,merchant_id,pass_id)
           SELECT gen_random_uuid(),merchant_id,id FROM apple_wallet_passes""",
        """INSERT INTO marketing_campaigns (id,merchant_id,created_by_user_id,title,message,target_type,status,execution_key,started_at,completed_at)
           SELECT gen_random_uuid(),id,:admin,'Fixture','Fixture','ALL_CUSTOMERS','COMPLETED',gen_random_uuid(),
             statement_timestamp()-interval '3 days',statement_timestamp()-interval '3 days' FROM bench_merchants CROSS JOIN generate_series(1,2)""",
        """INSERT INTO marketing_campaign_recipients (campaign_id,customer_id,merchant_id,google_status)
           SELECT p.id,c.id,c.merchant_id,'SKIPPED' FROM marketing_campaigns p JOIN bench_customers c ON p.merchant_id=c.merchant_id WHERE c.n%10=0""",
        """INSERT INTO subscriptions (id,merchant_id,subscription_type,starts_at,expires_at,branch_count,original_price,final_price,pricing_snapshot,created_by)
           SELECT gen_random_uuid(),id,'ANNUAL',statement_timestamp()-interval '2 months',statement_timestamp()+interval '10 months',
               5,1200,1100,'{}',:admin FROM bench_merchants WHERE n>1""",
        """INSERT INTO subscription_branches (merchant_id,subscription_id,branch_id)
           SELECT s.merchant_id,s.id,b.id FROM subscriptions s JOIN bench_branches b ON s.merchant_id=b.merchant_id WHERE s.subscription_type='ANNUAL'""",
        """INSERT INTO subscription_payments (id,merchant_id,subscription_id,payment_type,payment_method,original_amount,amount,
                   paid_at,recorded_by,idempotency_key,request_fingerprint,pricing_snapshot)
           SELECT gen_random_uuid(),s.merchant_id,s.id,'NEW_SUBSCRIPTION','BANK_TRANSFER',1200,1100,s.starts_at,:admin,
             gen_random_uuid(),repeat('c',64),'{}' FROM subscriptions s WHERE s.subscription_type='ANNUAL'""",
    )
    async with factory.begin() as db:
        for sql in statements:
            await db.execute(
                text(sql),
                {
                    "primary": merchant.id,
                    "employee_role": EMPLOYEE_ROLE,
                    "hash": sample_hash,
                    "admin": administrator.id,
                    "customers_per_merchant": customers_per_merchant,
                },
            )
    async with factory.begin() as db:
        await db.execute(text("ANALYZE"))


def percentile(values, p):
    return sorted(values)[ceil(len(values) * p) - 1]


async def plan(db, label, sql, args):
    explain = "EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + sql
    if isinstance(args, tuple):
        connection = await db.connection()
        raw = (await connection.exec_driver_sql(explain, args)).scalar()
    else:
        raw = await db.scalar(text(explain), args)
    report = (json.loads(raw) if isinstance(raw, str) else raw)[0]

    def nodes(node):
        yield {
            k: node[k]
            for k in (
                "Node Type",
                "Index Name",
                "Relation Name",
                "Plan Rows",
                "Actual Rows",
                "Actual Loops",
            )
            if k in node
        }
        for child in node.get("Plans", []):
            yield from nodes(child)

    print(
        "T11 PLAN",
        label,
        {
            "planning_ms": report["Planning Time"],
            "execution_ms": report["Execution Time"],
            "shared_hits": report["Plan"]["Shared Hit Blocks"],
            "shared_reads": report["Plan"]["Shared Read Blocks"],
            "temp_writes": report["Plan"].get("Temp Written Blocks", 0),
            "nodes": list(nodes(report["Plan"])),
        },
    )


async def test_analytics_and_operational_workload(
    browser, factory, make_tenant, make_user, login, sample_hash
):
    sample_size = int(os.getenv("LOYALTY_CHECKPOINT_SAMPLES", "8"))
    assert sample_size in (8, 100)
    tenant = await make_tenant("Benchmark Primary")
    merchant, branches = tenant
    admin = await make_user("benchmark-platform", role=RoleName.SUPER_ADMIN)
    owner = await make_user(
        "benchmark-owner", tenant=tenant, role=RoleName.MERCHANT_OWNER
    )
    employee = await make_user("benchmark-employee", tenant=tenant)
    employees = [employee]
    if sample_size == 100:
        for number in range(3):
            employees.append(
                await make_user(f"benchmark-operator-{number}", tenant=tenant)
            )
    await seed(
        factory,
        merchant,
        admin,
        sample_hash,
        customers_per_merchant=2000 if sample_size == 100 else 1000,
    )
    engine = factory.kw["bind"].sync_engine
    capture = ContextVar("t11_metrics", default=None)
    expensive_reads = []

    def before(conn, cursor, statement, parameters, context, executemany):
        stats = capture.get()
        if stats is not None:
            stats[0] += 1
            context.analytics_started = perf_counter()
            if not expensive_reads and statement.startswith(
                "WITH customer_population AS MATERIALIZED"
            ):
                expensive_reads.append((statement, parameters))

    def after(conn, cursor, statement, parameters, context, executemany):
        stats = capture.get()
        if stats is not None:
            stats[1] += (perf_counter() - context.analytics_started) * 1000

    async def measured(action):
        stats = [0, 0.0]
        token = capture.set(stats)
        started = perf_counter()
        try:
            response = await action()
            assert response.status_code in (200, 201), response.text
            return (
                (perf_counter() - started) * 1000,
                stats[0],
                stats[1],
                len(response.content),
            )
        finally:
            capture.reset(token)

    def show(label, rows, concurrency, elapsed=None):
        times = [row[0] for row in rows]
        print(
            "T11 BENCH",
            label,
            {
                "n": len(rows),
                "concurrency": concurrency,
                "p50_ms": round(median(times), 2),
                "p95_ms": round(percentile(times, 0.95), 2),
                "sql": sorted({row[1] for row in rows}),
                "db_median_ms": round(median(row[2] for row in rows), 2),
                "p50_bytes": median(row[3] for row in rows),
                "p99_ms": round(percentile(times, 0.99), 2)
                if len(times) >= 100
                else None,
                "requests_per_sec": round(len(rows) / elapsed, 2) if elapsed else None,
            },
        )

    async with AsyncExitStack() as clients:
        platform = await clients.enter_async_context(browser())
        staff = await clients.enter_async_context(browser())
        clerks = [await clients.enter_async_context(browser()) for _ in employees]
        clerk = clerks[0]
        for client, account in (
            (platform, admin),
            (staff, owner),
            *zip(clerks, employees),
        ):
            assert (await login(client, account.username)).status_code == 200
        for actor in employees:
            assert (
                await staff.put(
                    f"{ROOT}/my/employees/{actor.id}/permissions",
                    json={
                        "permissions": [
                            "customers.create",
                            "customers.view",
                            "loyalty.earn",
                            "loyalty.reverse",
                            "loyalty.transactions.view",
                            "rewards.redeem",
                        ],
                    },
                )
            ).status_code == 200
        branch = branches[0]
        customer = (
            await staff.post(
                f"{ROOT}/my/customers",
                json={
                    "full_name": "Operational Benchmark",
                    "date_of_birth": "1990-02-28",
                    "phone": "+12025550183",
                    "registration_branch_id": str(branch.id),
                },
            )
        ).json()
        reward = (
            await staff.post(
                f"{ROOT}/my/rewards",
                json={
                    "name_ar": "اسم تجريبي",
                    "name_en": "Benchmark",
                    "reward_type": "FREE_ITEM",
                    "points_required": 1,
                },
            )
        ).json()
        data = {"customer_id": customer["id"], "branch_id": str(branch.id)}
        details = (await staff.get(f"{ROOT}/my/customers/{customer['id']}")).json()

        operator = staff
        earning_id = None

        def lookup():
            return operator.post(
                f"{ROOT}/my/loyalty/customer-lookup",
                json={"loyalty_code": details["loyalty_code"]},
            )

        async def earning(at=branch):
            payload = {**data, "branch_id": str(at.id), "purchase_amount": "30"}
            nonlocal earning_id
            preview = await operator.post(
                f"{ROOT}/my/loyalty/earn/preview", json=payload
            )
            assert preview.status_code == 200, preview.text
            rv = preview.json()
            response = await operator.post(
                f"{ROOT}/my/loyalty/transactions",
                json={
                    **payload,
                    "settings_version": rv["settings_version"],
                    "expected_balance_before": rv["balance_before"],
                    "idempotency_key": str(uuid4()),
                },
            )
            assert response.status_code == 201, response.text
            earning_id = response.json()["id"]
            return response

        async def redemption(reward_id=reward["id"]):
            payload = {**data, "reward_id": reward_id}
            preview = await operator.post(
                f"{ROOT}/my/rewards/redemptions/preview", json=payload
            )
            assert preview.status_code == 200, preview.text
            return await operator.post(
                f"{ROOT}/my/rewards/redemptions",
                json={
                    **payload,
                    **{
                        key: preview.json()[key]
                        for key in (
                            "settings_version",
                            "reward_revision",
                            "balance_revision",
                        )
                    },
                    "idempotency_key": str(uuid4()),
                },
            )

        async def reversal():
            return await operator.post(
                f"{ROOT}/my/loyalty/transactions/{earning_id}/reversals",
                json={
                    "branch_id": str(branch.id),
                    "reason": "Synthetic correction",
                    "idempotency_key": str(uuid4()),
                },
            )

        async def claim_jobs():
            async with factory() as db:
                claims = await _claim_jobs(db)
                assert claims
                await db.rollback()
            return Response(status_code=200)

        assert (await earning()).status_code == 201
        assert (await earning(branches[1])).status_code == 201
        cross_reward = (
            await staff.post(
                f"{ROOT}/my/rewards",
                json={
                    "name_ar": "اسم تجريبي",
                    "name_en": "Cross-branch benchmark",
                    "replace_active_reward_id": reward["id"],
                    "reward_type": "FREE_ITEM",
                    "points_required": 5,
                },
            )
        ).json()
        cross = await redemption(cross_reward["id"])
        assert cross.status_code == 201 and len(cross.json()["allocations"]) == 2
        assert (
            await staff.patch(
                f"{ROOT}/my/rewards/{reward['id']}",
                json={
                    "is_active": True,
                    "replace_active_reward_id": cross_reward["id"],
                },
            )
        ).status_code == 200
        operational = {
            "lookup": lookup,
            "earning_flow": earning,
            "redemption_flow": redemption,
        }
        if sample_size == 100:
            for _ in range(100):
                assert (await earning()).status_code == 201
            operational.update(
                {
                    "reversal": reversal,
                    "identity": lambda: operator.get(f"{ROOT}/auth/me"),
                    "customer_search": lambda: operator.get(
                        f"{ROOT}/my/customers",
                        params={"search": "Performance", "page": 3},
                    ),
                    "history": lambda: operator.get(
                        f"{ROOT}/my/loyalty/transactions", params={"page": 4}
                    ),
                    "job_claim": claim_jobs,
                }
            )
        event.listen(engine, "before_cursor_execute", before)
        event.listen(engine, "after_cursor_execute", after)
        try:
            samples = {name: [] for name in operational}
            started = perf_counter()
            isolated_time = {name: 0.0 for name in operational}
            for index in range(sample_size):
                if sample_size == 100:
                    operator = clerks[index % len(clerks)]
                for name, action in operational.items():
                    measured_row = await measured(action)
                    isolated_time[name] += measured_row[0] / 1000
                    samples[name].append(measured_row)
            for name, rows in samples.items():
                show(
                    (
                        "baseline_"
                        if os.getenv("LOYALTY_ANALYTICS_BASELINE")
                        else "isolated_"
                    )
                    + name,
                    rows,
                    1,
                    isolated_time[name],
                )
            print("T11 BASE CONTROL", round(perf_counter() - started, 2))
            if os.getenv("LOYALTY_ANALYTICS_BASELINE"):
                return

            endpoints = (
                (platform, "analytics/admin/overview", {}),
                (
                    platform,
                    "analytics/admin/merchants",
                    {"preset": "ALL_TIME", "page_size": 10},
                ),
                (staff, "analytics/merchant/overview", {}),
                (
                    staff,
                    "analytics/merchant/customers",
                    {"preset": "ALL_TIME", "page_size": 20},
                ),
                (staff, "analytics/merchant/branches", {"branch_id": branch.id}),
                (staff, "analytics/merchant/employees", {"page": 2, "page_size": 10}),
                (clerk, "analytics/employee/leaderboard", {"limit": 5}),
                (staff, "analytics/merchant/loyalty", {}),
                (staff, "analytics/merchant/wallet", {}),
                (staff, "analytics/merchant/marketing", {}),
                (staff, "auth/me", {}),
                (staff, "my/customers", {"search": customer["phone"]}),
                (staff, f"my/customers/{customer['id']}", {"include_history": False}),
                (staff, "my/loyalty/transactions", {"page_size": 20}),
                (staff, "analytics/merchant/dashboard", {}),
                (staff, "my/marketing/campaigns", {}),
                (staff, "my/subscription/branches", {}),
            )
            if sample_size == 100:
                endpoints += (
                    (platform, "subscriptions/analytics", {}),
                    (staff, "my/employees", {}),
                    (platform, "merchants", {}),
                )
            for client, path, params in endpoints:

                def read():
                    return client.get(f"{ROOT}/{path}", params=params)

                show(path + " first", [await measured(read)], 1)
                stamp = perf_counter()
                rows = []
                for _ in range(sample_size // 4):
                    rows.extend(
                        await asyncio.gather(*(measured(read) for _ in range(4)))
                    )
                show(path + " warm", rows, 4, perf_counter() - stamp)
            line = f"{ROOT}/analytics/merchant/customers"
            small = await measured(lambda: staff.get(line, params={"page_size": 1}))
            larger = await measured(lambda: staff.get(line, params={"page_size": 30}))
            assert small[1] == larger[1] and larger[3] < 60_000
            print("T11 PAGE SQL", small[1], larger[1])
            mixed = {name: [] for name in operational}
            reporting = []
            finished = asyncio.Event()

            async def issue_reports():
                while not finished.is_set():
                    reporting.append(
                        await measured(
                            lambda: staff.get(
                                f"{ROOT}/analytics/merchant/customers",
                                params={"preset": "ALL_TIME"},
                            )
                        )
                    )

            started = perf_counter()
            if sample_size == 100:
                async with asyncio.TaskGroup() as concurrent:
                    for _ in range(3):
                        concurrent.create_task(issue_reports())
                    try:
                        for index in range(sample_size):
                            operator = clerks[index % len(clerks)]
                            for name, action in operational.items():
                                mixed[name].append(await measured(action))
                    finally:
                        finished.set()
                show("mixed_reports", reporting, 4, perf_counter() - started)
            else:
                for _ in range(sample_size):
                    for name, action in operational.items():
                        result, *_ = await asyncio.gather(
                            measured(action),
                            *(
                                measured(
                                    lambda: staff.get(
                                        f"{ROOT}/analytics/merchant/customers",
                                        params={"preset": "ALL_TIME"},
                                    )
                                )
                                for _ in range(3)
                            ),
                        )
                        mixed[name].append(result)
            for name, rows in mixed.items():
                show("mixed_" + name, rows, 4, perf_counter() - started)
        finally:
            event.remove(engine, "before_cursor_execute", before)
            event.remove(engine, "after_cursor_execute", after)
    assert engine.pool.checkedout() == 0
    print("T11 CONNECTIONS", {"checked_out_after_workload": engine.pool.checkedout()})
    async with factory.begin() as db:
        await plan(db, "all-time customer population", *expensive_reads[0])
        await db.execute(
            text(
                "DROP INDEX IF EXISTS ix_loyalty_transactions_reporting_date, ix_loyalty_transactions_merchant_actor_date"
            )
        )
        sql = """SELECT count(*),sum(t.points_delta) FROM loyalty_transactions t LEFT JOIN loyalty_transactions r
           ON r.reversed_transaction_id=t.id AND r.merchant_id=t.merchant_id
           WHERE t.created_at>=statement_timestamp()-interval '7 days' AND t.created_at<statement_timestamp()
             AND t.transaction_type='EARN' AND r.id IS NULL"""
        await plan(db, "global week before", sql, {})
        await db.execute(
            text(
                "CREATE INDEX ix_loyalty_transactions_reporting_date ON loyalty_transactions(created_at)"
            )
        )
        await plan(db, "global week candidate", sql, {})
        global_bytes = await db.scalar(
            text("SELECT pg_relation_size('ix_loyalty_transactions_reporting_date')")
        )
        await db.execute(text("DROP INDEX ix_loyalty_transactions_reporting_date"))
        actor_sql = sql.replace(
            "WHERE t.created_at",
            "WHERE t.merchant_id=:merchant AND t.actor_user_id=:actor AND t.created_at",
        )
        actor = await db.scalar(
            text(
                "SELECT id FROM users WHERE merchant_id=:merchant AND username LIKE 'bench-%' ORDER BY username LIMIT 1"
            ),
            {"merchant": merchant.id},
        )
        args = {"merchant": merchant.id, "actor": actor}
        await plan(db, "actor week before", actor_sql, args)
        await db.execute(
            text(
                "CREATE INDEX ix_loyalty_transactions_merchant_actor_date ON loyalty_transactions(merchant_id,actor_user_id,created_at)"
            )
        )
        await plan(db, "actor week candidate", actor_sql, args)
        actor_bytes = await db.scalar(
            text(
                "SELECT pg_relation_size('ix_loyalty_transactions_merchant_actor_date')"
            )
        )
        print(
            "T11 INDEX BYTES",
            {"reporting_date": global_bytes, "merchant_actor_date": actor_bytes},
        )
