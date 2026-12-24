"""Migration 019: one document can be erased, and erasure honours the scope token.

**One document.** The archive keeps every version of a file, which is the point of it,
and also means a password synced by mistake stays in `history` after the file is
corrected. The only way to remove it was to erase the whole corpus: every other
document's history went with it. `mindpalace_erase_document` removes every version of
one document and leaves the others alone.

Two things outside the document refer to it. A saved snapshot lists the versions that
existed at a moment, and loses the ones erased. A line in another document may record
that it replaced one of the erased lines; that link is cleared, and nothing else about
the line changes. Clearing it is the one UPDATE the archive accepts, only from inside
this function: the trigger checks that the statement runs with the rights of the table's
owner, which the application's role does not have.

**The scope token.** Migration 015 made reads refuse a tenant scope that carries no
valid token when enforcement is on. `mindpalace_erase_corpus` still took the scope at
face value, so an application role that could read nothing of another tenant's could
erase it. Both functions now ask `mp_verified_scope_corpora`, as the row policies do.
"""

from alembic import op

revision = "019_erase_one_document"
down_revision = "018_sync_record"
branch_labels = None
depends_on = None

_LOCK = """
            PERFORM pg_advisory_xact_lock(
                ('x' || substr(encode(sha256(convert_to('memory:' || target, 'UTF8')), 'hex'),
                               1, 16))::bit(64)::bigint
            );
"""

#: As the row policies decide it: an unrestricted scope only for a role that reads every
#: row anyway, and a scope with a valid token wherever tokens are enforced.
_VERIFIED = """
            allowed := mp_verified_scope_corpora();
            IF NOT ('*' = ANY (allowed) OR target = ANY (allowed)) THEN
                IF coalesce(current_setting('mindpalace.tenant_scope', true), '') = '' THEN
                    RAISE EXCEPTION 'no tenant scope' USING ERRCODE = '42501';
                END IF;
                RAISE EXCEPTION 'corpus not found' USING ERRCODE = '42501';
            END IF;
"""

#: Migration 010's check, for the downgrade.
_AT_FACE_VALUE = """
            allowed := string_to_array(
                coalesce(current_setting('mindpalace.tenant_scope', true), ''), ',');
            IF NOT (allowed = ARRAY['{*}'] AND (
                    current_setting('is_superuser', true) = 'on'
                    OR pg_has_role(session_user,
                                   pg_get_userbyid((SELECT relowner FROM pg_class
                                                    WHERE oid = 'corpora'::regclass)),
                                   'USAGE'))) THEN
                IF coalesce(array_length(allowed, 1), 0) = 0 OR allowed = ARRAY[''] THEN
                    RAISE EXCEPTION 'no tenant scope' USING ERRCODE = '42501';
                END IF;
                IF NOT (target = ANY (allowed)) THEN
                    RAISE EXCEPTION 'corpus not found' USING ERRCODE = '42501';
                END IF;
            END IF;
"""


def _erase_corpus(guard: str) -> str:
    return f"""
        CREATE OR REPLACE FUNCTION mindpalace_erase_corpus(target CHAR(64))
        RETURNS JSONB
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = public, pg_temp AS $$
        DECLARE
            allowed text[];
            report  jsonb := '{{}}'::jsonb;
            one     text;
            removed int;
        BEGIN
            target := btrim(target::text);
            IF target = '' THEN
                RAISE EXCEPTION 'no corpus named' USING ERRCODE = '22023';
            END IF;
{guard}
            IF NOT EXISTS (SELECT 1 FROM corpora WHERE id = target) THEN
                RETURN jsonb_build_object('corpus_id', target, 'deleted', false,
                                          'reason', 'corpus_not_found', 'removed', report);
            END IF;
{_LOCK}
            PERFORM set_config('mindpalace.erasure', 'on', true);

            FOREACH one IN ARRAY ARRAY[
                'memory_snapshot_seals', 'memory_snapshot_versions',
                'memory_snapshots', 'memory_evidence', 'memory_claims',
                'memory_chunks', 'memory_versions', 'memory_claim_embeddings',
                'memory_documents'
            ] LOOP
                EXECUTE format('DELETE FROM %I WHERE corpus_id = %L', one, target);
                GET DIAGNOSTICS removed = ROW_COUNT;
                report := report || jsonb_build_object(one, removed);
            END LOOP;

            DELETE FROM chunks WHERE doc_id IN
                (SELECT id FROM documents WHERE corpus_id = target);
            GET DIAGNOSTICS removed = ROW_COUNT;
            report := report || jsonb_build_object('chunks', removed);

            FOREACH one IN ARRAY ARRAY[
                'documents', 'ingestion_manifest', 'memory_principal_corpora'
            ] LOOP
                EXECUTE format('DELETE FROM %I WHERE corpus_id = %L', one, target);
                GET DIAGNOSTICS removed = ROW_COUNT;
                report := report || jsonb_build_object(one, removed);
            END LOOP;

            DELETE FROM corpora WHERE id = target;
            GET DIAGNOSTICS removed = ROW_COUNT;
            report := report || jsonb_build_object('corpora', removed);

            PERFORM set_config('mindpalace.erasure', 'off', true);

            RETURN jsonb_build_object('corpus_id', target, 'deleted', true,
                                      'reason', NULL, 'removed', report);
        END
        $$
    """


_ERASE_DOCUMENT = f"""
        CREATE OR REPLACE FUNCTION mindpalace_erase_document(target CHAR(64), doc_path TEXT)
        RETURNS JSONB
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = public, pg_temp AS $$
        DECLARE
            allowed  text[];
            report   jsonb := '{{}}'::jsonb;
            one      text;
            removed  int;
            archived text;
            live     text[];
        BEGIN
            target := btrim(target::text);
            IF target = '' THEN
                RAISE EXCEPTION 'no corpus named' USING ERRCODE = '22023';
            END IF;
{_VERIFIED}
{_LOCK}
            SELECT id INTO archived FROM memory_documents
             WHERE corpus_id = target AND path = doc_path;
            SELECT coalesce(array_agg(id::text), ARRAY[]::text[]) INTO live FROM documents
             WHERE corpus_id = target AND path = doc_path;
            IF archived IS NULL AND cardinality(live) = 0 THEN
                RETURN jsonb_build_object('corpus_id', target, 'deleted', false,
                                          'reason', 'document_not_found', 'removed', report);
            END IF;

            -- Another document's line that says it replaced one of these.
            PERFORM set_config('mindpalace.erasure', 'detach', true);
            UPDATE memory_claims SET supersedes_id = NULL, supersession_basis = NULL
             WHERE corpus_id = target AND memory_document_id <> archived
               AND supersedes_id IN (SELECT id FROM memory_claims
                                      WHERE corpus_id = target
                                        AND memory_document_id = archived);
            GET DIAGNOSTICS removed = ROW_COUNT;
            report := report || jsonb_build_object('links_cleared', removed);

            PERFORM set_config('mindpalace.erasure', 'on', true);
            DELETE FROM memory_claim_embeddings WHERE corpus_id = target AND claim_id IN
                (SELECT id FROM memory_claims
                  WHERE corpus_id = target AND memory_document_id = archived);
            GET DIAGNOSTICS removed = ROW_COUNT;
            report := report || jsonb_build_object('memory_claim_embeddings', removed);

            FOREACH one IN ARRAY ARRAY[
                'memory_snapshot_versions', 'memory_evidence', 'memory_claims', 'memory_chunks'
            ] LOOP
                EXECUTE format(
                    'DELETE FROM %I WHERE corpus_id = %L AND version_id IN '
                    '(SELECT id FROM memory_versions '
                    ' WHERE corpus_id = %L AND memory_document_id = %L)',
                    one, target, target, archived);
                GET DIAGNOSTICS removed = ROW_COUNT;
                report := report || jsonb_build_object(one, removed);
            END LOOP;

            DELETE FROM memory_versions
             WHERE corpus_id = target AND memory_document_id = archived;
            GET DIAGNOSTICS removed = ROW_COUNT;
            report := report || jsonb_build_object('memory_versions', removed);
            DELETE FROM memory_documents WHERE corpus_id = target AND id = archived;
            GET DIAGNOSTICS removed = ROW_COUNT;
            report := report || jsonb_build_object('memory_documents', removed);

            DELETE FROM ingestion_manifest
             WHERE corpus_id = target AND (path = doc_path OR doc_id::text = ANY (live));
            GET DIAGNOSTICS removed = ROW_COUNT;
            report := report || jsonb_build_object('ingestion_manifest', removed);
            DELETE FROM chunks WHERE doc_id::text = ANY (live);
            GET DIAGNOSTICS removed = ROW_COUNT;
            report := report || jsonb_build_object('chunks', removed);
            DELETE FROM documents WHERE corpus_id = target AND id::text = ANY (live);
            GET DIAGNOSTICS removed = ROW_COUNT;
            report := report || jsonb_build_object('documents', removed);
            PERFORM set_config('mindpalace.erasure', 'off', true);

            -- What the last sync reported about the other files can quote this one, and
            -- the next sync has to look at them again.
            UPDATE ingestion_manifest
               SET sync_digest = NULL, sync_version_id = NULL, sync_report = NULL
             WHERE corpus_id = target;
            -- A process that keeps the archive in memory watches this row.
            UPDATE corpora SET name = name WHERE id = target;

            RETURN jsonb_build_object('corpus_id', target, 'deleted', true,
                                      'reason', NULL, 'removed', report);
        END
        $$
    """

_DETACH = """
            -- Erasing one document clears the links other documents hold to its lines.
            -- Only a role with the table owner's rights can: inside the erasure function
            -- that is who the statement runs as. The application's role has none of them,
            -- so setting the variable gains it nothing.
            IF TG_OP = 'UPDATE' AND TG_TABLE_NAME = 'memory_claims'
               AND current_setting('mindpalace.erasure', true) = 'detach'
               AND pg_has_role(current_user,
                   (SELECT relowner FROM pg_class WHERE oid = TG_RELID), 'USAGE') THEN
                RETURN NULL;
            END IF;
"""


def _reject_mutation(detach: str) -> str:
    return f"""
        CREATE OR REPLACE FUNCTION memory_reject_mutation() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            -- DELETE is permitted only during an authorized erasure. TRUNCATE is refused
            -- unconditionally, and so is an UPDATE of what a line says or when it held:
            -- there is no reason to rewrite an archived fact.
            IF TG_OP = 'DELETE'
               AND current_setting('mindpalace.erasure', true) = 'on' THEN
                RETURN NULL;
            END IF;
{detach}
            RAISE EXCEPTION 'memory archive is append-only' USING ERRCODE = '23514';
        END $$
    """


def upgrade() -> None:
    op.execute(_reject_mutation(_DETACH))
    op.execute(_erase_corpus(_VERIFIED))
    op.execute(_ERASE_DOCUMENT)
    op.execute("REVOKE EXECUTE ON FUNCTION mindpalace_erase_document(CHAR(64), TEXT) FROM PUBLIC")
    op.execute(
        "DO $$ BEGIN "
        "IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'mindpalace_runtime') THEN "
        "GRANT EXECUTE ON FUNCTION mindpalace_erase_document(CHAR(64), TEXT) "
        "TO mindpalace_runtime; END IF; END $$"
    )


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS mindpalace_erase_document(CHAR(64), TEXT)")
    op.execute(_erase_corpus(_AT_FACE_VALUE))
    op.execute(_reject_mutation(""))
