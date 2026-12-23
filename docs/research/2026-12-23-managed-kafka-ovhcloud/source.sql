-- Synthetic HR source for the Kafka spike. Safe to run more than once.
CREATE TABLE IF NOT EXISTS employee (
    id int PRIMARY KEY,
    name text NOT NULL,
    unit text NOT NULL,
    probe_run text,
    probe_seq int
);

INSERT INTO employee (id, name, unit, probe_run, probe_seq) VALUES
    (1, 'Medewerker Een', 'HR', NULL, 0),
    (2, 'Medewerker Twee', 'ICT', NULL, 0),
    (3, 'Medewerker Drie', 'FIN', NULL, 0)
ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS probe_stop (
    run_id text PRIMARY KEY
);

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_publication WHERE pubname = 'spike_pub') THEN
        CREATE PUBLICATION spike_pub FOR TABLE employee;
    END IF;
END
$$;

-- Call with CALL, outside a transaction block, because it commits in the loop.
CREATE OR REPLACE PROCEDURE probe_tick(run text)
LANGUAGE plpgsql
AS $$
BEGIN
    UPDATE employee SET probe_seq = 0 WHERE id = 1;
    COMMIT;
    LOOP
        EXIT WHEN EXISTS (SELECT 1 FROM probe_stop WHERE run_id = run);
        PERFORM pg_sleep(1);
        UPDATE employee
           SET probe_seq = coalesce(probe_seq, 0) + 1, probe_run = run
         WHERE id = 1;
        COMMIT;
    END LOOP;
END
$$;
