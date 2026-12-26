# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Raunak Dey

"""The schema on a PostgreSQL that has pgvector and not pgcrypto or pg_trgm.

The first migration creates all three, and the PostgreSQL that `verilore init` brings has
only the first: the other two come with a server's own extras. The schema calls one
function of each, so where an extension is not to be had, that function is defined in its
place. The migration is left as it is. It is one of the files the frozen evaluation was
recorded over, and on a server that has the extensions nothing here runs.
"""

from __future__ import annotations

from sqlalchemy import event, text

#: pgcrypto's `hmac`, for the one algorithm the scope tokens use.
HMAC = """
    CREATE OR REPLACE FUNCTION hmac(data bytea, key bytea, type text) RETURNS bytea
    LANGUAGE plpgsql IMMUTABLE STRICT PARALLEL SAFE AS $body$
    DECLARE
        padded bytea := CASE WHEN length(key) > 64 THEN sha256(key) ELSE key END;
        inside bytea;
        outside bytea;
    BEGIN
        IF type <> 'sha256' THEN
            RAISE EXCEPTION USING MESSAGE = 'only sha256 is available here, not ' || type;
        END IF;
        padded := padded || decode(repeat('00', 64 - length(padded)), 'hex');
        inside := padded;
        outside := padded;
        FOR i IN 0..63 LOOP
            inside := set_byte(inside, i, get_byte(padded, i) # 54);
            outside := set_byte(outside, i, get_byte(padded, i) # 92);
        END LOOP;
        RETURN sha256(outside || sha256(inside || data));
    END $body$
"""

#: pg_trgm's `similarity`: the share of two texts' trigrams that both have.
SIMILARITY = """
    CREATE OR REPLACE FUNCTION similarity(one text, other text) RETURNS real
    LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE AS $body$
        SELECT coalesce(
            count(*) FILTER (WHERE sides = 2)::real / nullif(count(*), 0), 0)::real
        FROM (
            SELECT count(DISTINCT side) AS sides
            FROM (VALUES (1, one), (2, other)) AS given (side, words)
            CROSS JOIN regexp_split_to_table(lower(words), '[^[:alnum:]]+') AS word
            CROSS JOIN generate_series(1, length(word) + 1) AS at
            WHERE word <> ''
            GROUP BY substr('  ' || word || ' ', at, 3)
        ) AS trigrams
    $body$
"""

_INSTEAD = {"pgcrypto": HMAC, "pg_trgm": SIMILARITY}


def stand_in(connection) -> None:
    """Define the functions where the migrations ask for an extension that is not there."""
    available = set(connection.execute(text("SELECT name FROM pg_available_extensions")).scalars())
    connection.rollback()
    missing = {
        f"CREATE EXTENSION IF NOT EXISTS {name}": function
        for name, function in _INSTEAD.items()
        if name not in available
    }
    if not missing:
        return

    @event.listens_for(connection, "before_cursor_execute", retval=True)
    def instead(_conn, _cursor, statement, parameters, _context, _many):
        return missing.get(statement.strip(), statement), parameters
