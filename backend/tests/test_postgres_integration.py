"""PostgreSQL integration tests (Phase 2.4) — run ONLY against a disposable DB.

Skipped unless both env vars are set:
  MEDIMIND_DISPOSABLE_DATABASE_URL  direct PostgreSQL/Supabase connection
                                    string for a THROWAWAY project/database
  MEDIMIND_DISPOSABLE_CONFIRMED=1   operator confirmation it is disposable

Migrations must already be applied to that database in documented order
(see docs/medicine-database.md §8/§12; vanilla PostgreSQL also needs the
anon/authenticated/service_role roles, pg_trgm, and an auth.uid() stub
that Supabase provides itself). Tests create only synthetic rows and
delete them afterwards. Never point this at production.
"""

import os
import uuid

import pytest

psycopg = pytest.importorskip("psycopg")

DSN = os.environ.get("MEDIMIND_DISPOSABLE_DATABASE_URL", "")
CONFIRMED = os.environ.get("MEDIMIND_DISPOSABLE_CONFIRMED") == "1"

pytestmark = pytest.mark.skipif(
    not (DSN and CONFIRMED),
    reason="disposable-database integration env not configured (MEDIMIND_DISPOSABLE_DATABASE_URL + CONFIRMED=1)",
)


@pytest.fixture(scope="module")
def conn():
    connection = psycopg.connect(DSN, autocommit=True)
    yield connection
    connection.close()


def _make_medicine(cur, name, country="IN", published=False, verified=False):
    suffix = uuid.uuid4().hex[:8]
    status = "verified" if verified else "pending_review"
    reviewer = "Reviewer" if verified else None
    cur.execute(
        """
        insert into public.medicines (generic_name, normalized_name, strength_normalized,
          dosage_form_normalized, route_normalized, country_code, verification_status,
          verified_by, verified_at, is_published)
        values (%s, %s, '5 %%', 'tablet', 'oral', %s, %s, %s,
          case when %s then now() end, %s)
        returning id
        """,
        (f"{name}{suffix}", f"{name.lower()}{suffix}", country, status, reviewer, verified, published),
    )
    medicine_id = cur.fetchone()[0]
    cur.execute(
        """
        insert into public.medicine_sources (medicine_id, title, url, source_type,
          jurisdiction, licence_status, is_verified, verification_status, reviewer, verified_at)
        values (%s, 'Integration Source', 'https://example.invalid/integration',
          'regulator', %s, 'permitted', %s, %s, %s, case when %s then now() end)
        returning id
        """,
        (medicine_id, country, verified, status, reviewer, verified),
    )
    source_id = cur.fetchone()[0]
    cur.execute(
        """
        insert into public.medicine_claims (medicine_id, source_id, claim_type, claim_text,
          jurisdiction, is_verified, verification_status, reviewer, reviewed_at)
        values (%s, %s, 'indication', 'Integration rehearsal claim.', %s, %s, %s, %s,
          case when %s then now() end)
        """,
        (medicine_id, source_id, country, verified, status, reviewer, verified),
    )
    return medicine_id, source_id


def test_schema_objects_exist(conn):
    cur = conn.cursor()
    cur.execute("select table_name from information_schema.tables where table_schema='public'")
    tables = {r[0] for r in cur.fetchall()}
    assert {"medicines", "medicine_sources", "medicine_claims", "ingestion_runs", "medicine_audit_log"} <= tables

    cur.execute("select indexdef from pg_indexes where indexname='medicines_identity_unique'")
    indexdef = cur.fetchone()[0]
    assert "country_code" in indexdef

    cur.execute("select relrowsecurity from pg_class where relname='medicine_claims'")
    assert cur.fetchone()[0] is True


def test_dosage_claim_type_rejected_by_database(conn):
    cur = conn.cursor()
    medicine_id, source_id = _make_medicine(cur, "DosageProbe")
    try:
        cur.execute("begin")
        try:
            with pytest.raises(Exception):
                cur.execute(
                    "insert into public.medicine_claims (medicine_id, source_id, claim_type, claim_text, jurisdiction) "
                    "values (%s, %s, 'dosage', 'x', 'IN')",
                    (medicine_id, source_id),
                )
        finally:
            cur.execute("rollback")
    finally:
        cur.execute("delete from public.medicines where id=%s", (medicine_id,))


def test_identity_unique_per_country(conn):
    cur = conn.cursor()
    medicine_id, _ = _make_medicine(cur, "IdentityProbe", country="IN")
    us_id = None
    try:
        cur.execute("select normalized_name from public.medicines where id=%s", (medicine_id,))
        normalized = cur.fetchone()[0]

        cur.execute("begin")
        try:
            with pytest.raises(Exception):
                cur.execute(
                    "insert into public.medicines (generic_name, normalized_name, strength_normalized, "
                    "dosage_form_normalized, route_normalized, country_code) "
                    "values ('dup', %s, '5 %%', 'tablet', 'oral', 'IN')",
                    (normalized,),
                )
        finally:
            cur.execute("rollback")

        # Same identity under US must succeed.
        cur.execute(
            "insert into public.medicines (generic_name, normalized_name, strength_normalized, "
            "dosage_form_normalized, route_normalized, country_code) "
            "values ('dup-us', %s, '5 %%', 'tablet', 'oral', 'US') returning id",
            (normalized,),
        )
        us_id = cur.fetchone()[0]
    finally:
        cur.execute("delete from public.medicines where id = any(%s)", ([medicine_id] + ([us_id] if us_id else []),))


def test_rls_roles(conn):
    cur = conn.cursor()
    published_id, _ = _make_medicine(cur, "PublishedProbe", published=True, verified=True)
    pending_id, _ = _make_medicine(cur, "PendingProbe")
    try:
        try:
            cur.execute("set role anon")
        except Exception:
            pytest.skip("connection user cannot SET ROLE (expected on some pooled Supabase connections)")
        try:
            cur.execute("select id from public.medicines where id in (%s, %s)", (published_id, pending_id))
            visible = {r[0] for r in cur.fetchall()}
            assert visible == {published_id}

            cur.execute("set role authenticated")
            # Grant models differ (vanilla PG: no UPDATE grant, raises;
            # Supabase default privileges: grant exists but RLS has no
            # UPDATE policy, so zero rows are affected). Either way the
            # invariant is that the row must remain unpublished.
            try:
                cur.execute("update public.medicines set is_published=true where id=%s", (pending_id,))
            except Exception:
                pass
            cur.execute("reset role")
            cur.execute("select is_published from public.medicines where id=%s", (pending_id,))
            assert cur.fetchone()[0] is False
        finally:
            try:
                cur.execute("reset role")
            except Exception:
                pass
    finally:
        cur.execute("delete from public.medicines where id = any(%s)", ([published_id, pending_id],))


def test_identity_snapshot_rpc_consistency(conn):
    # Phase 2.9: identity_candidates_for_terms reads mappings+medicines
    # in ONE statement snapshot. Verified: (a) a writer transaction's
    # accept+verify+publish bundle is never partially visible,
    # (b) reject/unpublish flips behave the same way, (c) jurisdiction
    # is filtered inside the database, and (d) a REPEATABLE READ
    # reader's snapshot stays frozen across a committed writer flip --
    # the function obeys the calling transaction's snapshot.
    cur = conn.cursor()
    medicine_id, _ = _make_medicine(cur, "SnapshotProbe")
    cur.execute(
        """
        insert into public.medicine_identity_mappings (medicine_id, mapping_kind,
          proposed_rxcui, proposed_name, tty, match_classification,
          release_version, endpoint, retrieved_at)
        values (%s, 'generic', '424242', 'Snapshot Term', 'IN', 'exact_name',
          'synthetic', '/REST/rxcui/424242/properties', now())
        returning id
        """,
        (medicine_id,),
    )
    mapping_id = cur.fetchone()[0]

    def rpc(cursor, jurisdiction=None):
        cursor.execute(
            "select medicine_id from public.identity_candidates_for_terms(%s::text[], %s)",
            (["snapshot term"], jurisdiction),
        )
        return cursor.fetchall()

    reader = psycopg.connect(DSN, autocommit=False)
    writer = psycopg.connect(DSN, autocommit=False)
    rr = None
    try:
        rcur, wcur = reader.cursor(), writer.cursor()
        assert rpc(rcur) == []
        reader.commit()

        # Uncommitted accept+verify+publish bundle: reader sees nothing
        # (never mapping-without-medicine or medicine-without-mapping).
        wcur.execute(
            "update public.medicine_identity_mappings set review_status='accepted', "
            "reviewer='Snapshot Writer', reviewed_at=now() where id=%s",
            (mapping_id,),
        )
        wcur.execute(
            "update public.medicines set verification_status='verified', "
            "verified_by='Snapshot Writer', verified_at=now(), is_published=true where id=%s",
            (medicine_id,),
        )
        assert rpc(rcur) == []
        writer.commit()
        assert rpc(rcur) == [(medicine_id,)]  # both flips visible together
        reader.commit()

        # Jurisdiction is enforced inside the statement.
        assert rpc(rcur, "US") == []
        assert rpc(rcur, "IN") == [(medicine_id,)]
        reader.commit()

        # Reject flip: invisible while uncommitted, visible after commit.
        wcur.execute(
            "update public.medicine_identity_mappings set review_status='rejected' where id=%s",
            (mapping_id,),
        )
        assert rpc(rcur) == [(medicine_id,)]
        writer.commit()
        assert rpc(rcur) == []
        reader.commit()

        # Unpublish flip likewise (mappings accepted again first).
        wcur.execute(
            "update public.medicine_identity_mappings set review_status='accepted' where id=%s",
            (mapping_id,),
        )
        writer.commit()
        assert rpc(rcur) == [(medicine_id,)]
        reader.commit()
        wcur.execute("update public.medicines set is_published=false where id=%s", (medicine_id,))
        assert rpc(rcur) == [(medicine_id,)]
        writer.commit()
        assert rpc(rcur) == []
        reader.commit()

        # REPEATABLE READ: writer publishes; frozen reader still sees
        # the old snapshot until it commits.
        rr = psycopg.connect(DSN, autocommit=False)
        rr.set_isolation_level(psycopg.IsolationLevel.REPEATABLE_READ)
        rrcur = rr.cursor()
        assert rpc(rrcur) == []
        wcur.execute("update public.medicines set is_published=true where id=%s", (medicine_id,))
        writer.commit()
        assert rpc(rrcur) == []  # frozen snapshot governs the function
        rr.commit()
        assert rpc(rrcur) == [(medicine_id,)]
        rr.commit()
    finally:
        for connection in (rr, reader, writer):
            if connection is not None:
                connection.close()
        cur.execute("delete from public.medicines where id=%s", (medicine_id,))


def test_identity_mapping_normalization_trigger(conn):
    # Phase 2.7.2: the database trigger recomputes the normalized lookup
    # columns on every write, whatever the client sent (direct SQL here
    # deliberately sends wrong values).
    cur = conn.cursor()
    medicine_id, _ = _make_medicine(cur, "TriggerProbe")
    mapping_id = None
    try:
        cur.execute(
            """
            insert into public.medicine_identity_mappings (medicine_id, mapping_kind,
              proposed_rxcui, proposed_name, tty, match_classification, ingredient_name,
              release_version, endpoint, retrieved_at,
              proposed_name_normalized, ingredient_name_normalized, brand_name_normalized)
            values (%s, 'brand', '161', 'Acetaminophen 500 MG Oral Tablet [Tylenol]',
              'SBD', 'exact_name', 'Acetaminophen!!',
              '07-Dec-2026', '/REST/rxcui/161/properties', now(),
              'WRONG', 'WRONG', 'WRONG')
            returning id, proposed_name_normalized, ingredient_name_normalized,
              brand_name_normalized
            """,
            (medicine_id,),
        )
        row = cur.fetchone()
        mapping_id = row[0]
        assert row[1] == "acetaminophen 500 mg oral tablet tylenol"
        assert row[2] == "acetaminophen"
        assert row[3] == "tylenol"

        # Non-brand kinds never carry a brand key, even with brackets.
        cur.execute(
            """
            insert into public.medicine_identity_mappings (medicine_id, mapping_kind,
              proposed_rxcui, proposed_name, tty, match_classification,
              release_version, endpoint, retrieved_at, brand_name_normalized)
            values (%s, 'generic', '161', 'something [Else]', 'IN', 'exact_name',
              '07-Dec-2026', '/REST/rxcui/161/properties', now(), 'WRONG')
            returning id, brand_name_normalized
            """,
            (medicine_id,),
        )
        generic_row = cur.fetchone()
        generic_id = generic_row[0]
        assert generic_row[1] is None

        # Updates to the source columns re-normalize too.
        cur.execute(
            "update public.medicine_identity_mappings set proposed_name = 'New  Name--Test' "
            "where id = %s returning proposed_name_normalized",
            (mapping_id,),
        )
        assert cur.fetchone()[0] == "new name test"
        cur.execute("delete from public.medicine_identity_mappings where id = %s", (generic_id,))
    finally:
        cur.execute("delete from public.medicines where id=%s", (medicine_id,))
