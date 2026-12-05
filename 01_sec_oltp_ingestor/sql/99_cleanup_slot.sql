-- Drop the Debezium logical replication slot when the CDC bridge is parked.
-- Inactive slots prevent PostgreSQL from recycling WAL segments, which can fill
-- Neon Free Tier storage (0.5 GB) if left abandoned.

do $$
declare
    v_active boolean;
begin
    select active
    into v_active
    from pg_replication_slots
    where slot_name = 'edgar_debezium_slot';

    if found then
        if v_active then
            raise exception 'Replication slot edgar_debezium_slot is active; stop Debezium first (make cdc-down).';
        end if;
        perform pg_drop_replication_slot('edgar_debezium_slot');
        raise notice 'Dropped replication slot edgar_debezium_slot.';
    else
        raise notice 'Replication slot edgar_debezium_slot does not exist.';
    end if;
end
$$;
