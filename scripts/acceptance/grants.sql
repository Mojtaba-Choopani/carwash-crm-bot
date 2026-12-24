BEGIN;
DO $guard$
BEGIN
    IF current_database() <> 'appcarwash_acceptance'
       OR current_user <> 'appcarwash_acceptance_migrator'
       OR session_user <> current_user OR current_schema() <> 'public'
       OR host(inet_server_addr()) IS DISTINCT FROM '127.0.0.1'
       OR inet_server_port() IS DISTINCT FROM 5454
       OR EXISTS (SELECT FROM pg_roles WHERE rolname = current_user
                  AND (rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls)) THEN
        RAISE EXCEPTION 'Unexpected acceptance migration connection';
    END IF;
END
$guard$;

GRANT SELECT, INSERT ON public.accounts_carwashenrollmentrequest, public.accounts_carwashstatus,
    public.accounts_customermembership, public.accounts_customerrequest, public.accounts_marketerrequest,
    public.accounts_survey, public.accounts_visit, public.accounts_washadmin, public.accounts_washadminrequest
    TO appcarwash_acceptance_app;
GRANT SELECT, INSERT ON public.accounts_mobileotp, public.accounts_user TO appcarwash_acceptance_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON public.django_session TO appcarwash_acceptance_app;
GRANT SELECT (is_active, user_id) ON public.accounts_superadmin, public.accounts_marketer TO appcarwash_acceptance_app;
GRANT INSERT (is_active, user_id), UPDATE (is_active) ON public.accounts_marketer TO appcarwash_acceptance_app;
GRANT SELECT (id, enrollment_id, name, manager_first_name, manager_last_name, manager_mobile,
    address, description, latitude, longitude),
    INSERT (enrollment_id, name, manager_first_name, manager_last_name, manager_mobile,
    address, description, latitude, longitude),
    UPDATE (name, manager_first_name, manager_last_name, manager_mobile, address, description, latitude, longitude)
    ON public.accounts_carwash TO appcarwash_acceptance_app;
GRANT UPDATE (last_login, full_name, mobile, session_version) ON public.accounts_user TO appcarwash_acceptance_app;
GRANT UPDATE (challenge, digest, sent_at, failures, purpose) ON public.accounts_mobileotp TO appcarwash_acceptance_app;
GRANT UPDATE (promo_enabled) ON public.accounts_customermembership TO appcarwash_acceptance_app;
GRANT SELECT, INSERT ON public.accounts_groupmessage, public.accounts_groupmessagerecipient,
    public.accounts_webpushsubscription, public.accounts_webpushdelivery TO appcarwash_acceptance_app;
GRANT UPDATE (browser_session, active) ON public.accounts_webpushsubscription TO appcarwash_acceptance_app;
GRANT UPDATE (status, attempts, next_attempt_at) ON public.accounts_webpushdelivery TO appcarwash_acceptance_app;
GRANT UPDATE (status, reviewed_at) ON public.accounts_carwashenrollmentrequest TO appcarwash_acceptance_app;
GRANT UPDATE (status, reviewed_by_id, reviewed_at) ON public.accounts_customerrequest,
    public.accounts_marketerrequest, public.accounts_washadminrequest TO appcarwash_acceptance_app;
GRANT UPDATE (is_active) ON public.accounts_washadmin TO appcarwash_acceptance_app;
GRANT USAGE ON SEQUENCE public.accounts_marketerrequest_id_seq, public.accounts_user_id_seq
    TO appcarwash_acceptance_app;
COMMIT;
