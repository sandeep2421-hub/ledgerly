from tests.conftest import balance, deposit, idem, open_account, signup


async def test_deposit_withdraw_transfer(client):
    alice, bob = await signup(client), await signup(client)
    a, b = await open_account(client, alice), await open_account(client, bob)

    await deposit(client, alice, a, 10_000)
    r = await client.post(
        "/transfers",
        json={"source_account_id": a, "destination_account_id": b, "amount": 2_500},
        headers={**alice["headers"], **idem()},
    )
    assert r.status_code == 201, r.text
    assert r.json()["kind"] == "transfer"

    r = await client.post("/withdrawals", json={"account_id": b, "amount": 500}, headers={**bob["headers"], **idem()})
    assert r.status_code == 201

    assert await balance(client, alice, a) == 7_500
    assert await balance(client, bob, b) == 2_000


async def test_insufficient_funds_writes_nothing(client):
    alice, bob = await signup(client), await signup(client)
    a, b = await open_account(client, alice), await open_account(client, bob)
    await deposit(client, alice, a, 100)

    r = await client.post(
        "/transfers",
        json={"source_account_id": a, "destination_account_id": b, "amount": 101},
        headers={**alice["headers"], **idem()},
    )
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "insufficient_funds"
    assert await balance(client, alice, a) == 100
    entries = (await client.get(f"/accounts/{a}/entries", headers=alice["headers"])).json()["items"]
    assert len(entries) == 1  # just the deposit


async def test_cannot_move_money_from_someone_elses_account(client):
    alice, mallory = await signup(client), await signup(client)
    a, m = await open_account(client, alice), await open_account(client, mallory)
    await deposit(client, alice, a, 1_000)

    r = await client.post(
        "/transfers",
        json={"source_account_id": a, "destination_account_id": m, "amount": 1_000},
        headers={**mallory["headers"], **idem()},
    )
    assert r.status_code == 404
    assert (await client.get(f"/accounts/{a}", headers=mallory["headers"])).status_code == 404
    assert await balance(client, alice, a) == 1_000


async def test_currency_mismatch_rejected(client):
    alice = await signup(client)
    usd, eur = await open_account(client, alice, "USD"), await open_account(client, alice, "EUR")
    await deposit(client, alice, usd, 1_000)
    r = await client.post(
        "/transfers",
        json={"source_account_id": usd, "destination_account_id": eur, "amount": 10},
        headers={**alice["headers"], **idem()},
    )
    assert r.status_code == 409


async def test_validation(client):
    alice = await signup(client)
    a = await open_account(client, alice)
    bad = [
        {"account_id": a, "amount": 0},
        {"account_id": a, "amount": -5},
        {"account_id": "not-a-uuid", "amount": 5},
    ]
    for body in bad:
        r = await client.post("/deposits", json=body, headers={**alice["headers"], **idem()})
        assert r.status_code == 422, body
    r = await client.post(
        "/transfers",
        json={"source_account_id": a, "destination_account_id": a, "amount": 1},
        headers={**alice["headers"], **idem()},
    )
    assert r.status_code == 422


async def test_entries_keyset_pagination(client):
    alice = await signup(client)
    a = await open_account(client, alice)
    for i in range(1, 8):
        await deposit(client, alice, a, i)

    seen, cursor = [], None
    while True:
        params = {"limit": 3, **({"cursor": cursor} if cursor else {})}
        page = (await client.get(f"/accounts/{a}/entries", params=params, headers=alice["headers"])).json()
        seen += [e["amount"] for e in page["items"]]
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert seen == [7, 6, 5, 4, 3, 2, 1]
    # balance_after on the newest entry equals the running total.
    first = (await client.get(f"/accounts/{a}/entries", params={"limit": 1}, headers=alice["headers"])).json()
    assert first["items"][0]["balance_after"] == sum(range(1, 8))


async def test_reconciliation_holds_after_activity(client):
    admin = await signup(client, "admin@test.dev")
    alice, bob = await signup(client), await signup(client)
    a, b = await open_account(client, alice), await open_account(client, bob)
    await deposit(client, alice, a, 5_000)
    await client.post(
        "/transfers",
        json={"source_account_id": a, "destination_account_id": b, "amount": 1_234},
        headers={**alice["headers"], **idem()},
    )
    report = (await client.get("/admin/reconciliation", headers=admin["headers"])).json()
    assert report["ok"] is True
    assert report["currency_totals"] == {"USD": 0}
    assert report["balance_mismatches"] == [] and report["unbalanced_transactions"] == []


async def test_reverse_deposit_withdrawal_and_transfer(client):
    admin = await signup(client, "admin@test.dev")
    alice, bob = await signup(client), await signup(client)
    a, b = await open_account(client, alice), await open_account(client, bob)

    dep = await deposit(client, alice, a, 10_000)
    r = await client.post(
        "/transfers",
        json={"source_account_id": a, "destination_account_id": b, "amount": 4_000},
        headers={**alice["headers"], **idem()},
    )
    assert r.status_code == 201
    xfer = r.json()

    # Sender cannot claw back a transfer; recipient sees 404 for unknown too.
    r = await client.post(f"/transactions/{xfer['id']}/reverse", headers={**alice["headers"], **idem()})
    assert r.status_code == 404
    r = await client.post(
        "/transactions/00000000-0000-0000-0000-000000000000/reverse", headers={**alice["headers"], **idem()}
    )
    assert r.status_code == 404

    # Recipient refunds the transfer; idempotent replay returns the same reversal.
    rev_key = idem()
    r1 = await client.post(
        f"/transactions/{xfer['id']}/reverse",
        json={"description": "customer refund"},
        headers={**bob["headers"], **rev_key},
    )
    assert r1.status_code == 201, r1.text
    rev = r1.json()
    assert rev["kind"] == "reversal"
    assert rev["reversal_of"] == xfer["id"]
    assert rev["amount"] == 4_000
    assert await balance(client, alice, a) == 10_000
    assert await balance(client, bob, b) == 0

    r2 = await client.post(
        f"/transactions/{xfer['id']}/reverse",
        json={"description": "customer refund"},
        headers={**bob["headers"], **rev_key},
    )
    assert r2.status_code == 201
    assert r2.headers["idempotent-replayed"] == "true"
    assert r2.json()["id"] == rev["id"]

    # Double reversal (new key) and reversing a reversal are rejected.
    r = await client.post(f"/transactions/{xfer['id']}/reverse", headers={**bob["headers"], **idem()})
    assert r.status_code == 409
    r = await client.post(f"/transactions/{rev['id']}/reverse", headers={**bob["headers"], **idem()})
    assert r.status_code == 409

    # Deposit reversal restores balance to 0; withdrawal reversal restores withdrawn funds.
    r = await client.post("/withdrawals", json={"account_id": a, "amount": 2_500}, headers={**alice["headers"], **idem()})
    assert r.status_code == 201
    wd = r.json()
    # Cannot reverse deposit once part of the balance has been withdrawn.
    r = await client.post(f"/transactions/{dep['id']}/reverse", headers={**alice["headers"], **idem()})
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "insufficient_funds"

    r = await client.post(f"/transactions/{wd['id']}/reverse", headers={**alice["headers"], **idem()})
    assert r.status_code == 201
    r = await client.post(f"/transactions/{dep['id']}/reverse", headers={**alice["headers"], **idem()})
    assert r.status_code == 201
    assert await balance(client, alice, a) == 0

    report = (await client.get("/admin/reconciliation", headers=admin["headers"])).json()
    assert report["ok"] is True
    assert report["currency_totals"] == {"USD": 0}
