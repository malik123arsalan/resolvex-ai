-- Manual only. For public synthetic data. Switch Render writes to a backend-only
-- secret first. Do not run this for sensitive incidents or an anon writer.
begin;
set local lock_timeout = '3s';
set local statement_timeout = '15s';

alter table public.incident_log enable row level security;
alter table public.incident_reports enable row level security;

revoke all on public.incident_log, public.incident_reports from public, anon, authenticated;
grant select on public.incident_log, public.incident_reports to anon;
grant select, insert, update on public.incident_log to service_role;
grant select, insert on public.incident_reports to service_role;

drop policy if exists resolvex_demo_log_read on public.incident_log;
create policy resolvex_demo_log_read on public.incident_log for select to anon using (true);
drop policy if exists resolvex_demo_report_read on public.incident_reports;
create policy resolvex_demo_report_read on public.incident_reports for select to anon using (true);

do $check$
begin
    if exists (
        select from pg_policies where schemaname = 'public'
        and tablename in ('incident_log', 'incident_reports')
        and policyname not in ('resolvex_demo_log_read', 'resolvex_demo_report_read')
    ) or not exists (select from pg_roles where rolname = 'service_role' and rolbypassrls)
    or exists (
        select from pg_class c cross join pg_roles r
        where c.oid in ('public.incident_log'::regclass, 'public.incident_reports'::regclass)
        and r.rolname in ('anon','authenticated') and (
            not c.relrowsecurity or r.rolbypassrls or c.relowner = r.oid
            or has_table_privilege(r.oid, c.oid, 'INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER')
            or has_any_column_privilege(r.oid, c.oid, 'INSERT, UPDATE, REFERENCES')
        )
    ) then
        raise exception 'ResolveX role or policy mismatch. Review before applying.';
    end if;
end
$check$;
commit;
