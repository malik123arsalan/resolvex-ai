-- Disposable CI database only.
\set ON_ERROR_STOP on
create role anon nologin;
create role authenticated nologin;
create role service_role nologin bypassrls;
create table public.incident_log (id integer primary key, status text);
create table public.incident_reports (incident_id integer, summary text);
grant all on public.incident_log, public.incident_reports to anon, authenticated;
insert into public.incident_log values (1, 'detected');
\ir ../../supabase/rls_public_demo.sql
\ir ../../supabase/rls_public_demo.sql

set role service_role;
insert into public.incident_log values (2, 'auto_resolved');
update public.incident_log set status='reported' where id=2;
insert into public.incident_reports values (2, 'Synthetic case');
reset role;

set role anon;
do $$
begin
    if (select count(*) from public.incident_log) <> 2
       or (select count(*) from public.incident_reports) <> 1
    then raise exception 'Dashboard reads failed'; end if;
    begin
        update public.incident_log set status='rejected';
        raise exception 'Anonymous update succeeded';
    exception when insufficient_privilege then null; end;
    begin
        insert into public.incident_reports values (2, 'Invalid');
        raise exception 'Anonymous insert succeeded';
    exception when insufficient_privilege then null; end;
    begin
        delete from public.incident_log;
        raise exception 'Anonymous delete succeeded';
    exception when insufficient_privilege then null; end;
end $$;
reset role;
set role authenticated;
do $$
begin
    begin
        select 1 from public.incident_reports;
        raise exception 'Unexpected authenticated read';
    exception when insufficient_privilege then null; end;
end $$;
reset role;
