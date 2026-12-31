\set ON_ERROR_STOP on
BEGIN;

-- Run as the owner, after Alembic, in the dedicated application database.
SELECT current_database() AS application_db \gset
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
REVOKE ALL PRIVILEGES ON DATABASE :"application_db" FROM :"runtime_role";
REVOKE ALL PRIVILEGES ON SCHEMA public FROM :"runtime_role";
REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA public FROM :"runtime_role";
REVOKE ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public FROM :"runtime_role";

GRANT CONNECT ON DATABASE :"application_db" TO :"runtime_role";
GRANT USAGE ON SCHEMA public TO :"runtime_role";
GRANT SELECT ON audit_logs, auth_sessions, merchants, roles, permissions, user_permissions, branches, customers,
    customer_recovery_tokens, marketing_campaigns, marketing_campaign_recipients, loyalty_settings, loyalty_transactions,
    customer_branch_balances, loyalty_transaction_allocations, rewards, card_designs, apple_wallet_passes,
    apple_wallet_devices, apple_wallet_registrations, google_wallet_classes, google_wallet_objects, wallet_update_jobs,
    subscription_settings, subscriptions, subscription_branches, subscription_payments, subscription_payment_batches, users TO :"runtime_role";
GRANT INSERT ON audit_logs, auth_sessions, merchants, user_permissions, branches, customers, customer_recovery_tokens,
    marketing_campaigns, marketing_campaign_recipients, loyalty_settings, loyalty_transactions, customer_branch_balances,
    loyalty_transaction_allocations, rewards, card_designs, apple_wallet_passes, apple_wallet_devices,
    apple_wallet_registrations, google_wallet_classes, google_wallet_objects, wallet_update_jobs, subscriptions,
    subscription_branches, subscription_payments, subscription_payment_batches, users TO :"runtime_role";
GRANT UPDATE ON auth_sessions, merchants, branches, customers, customer_recovery_tokens, marketing_campaigns,
    marketing_campaign_recipients, loyalty_settings, customer_branch_balances, rewards, card_designs, apple_wallet_passes,
    apple_wallet_devices, apple_wallet_registrations, google_wallet_classes, google_wallet_objects, wallet_update_jobs,
    subscription_settings, subscriptions, users TO :"runtime_role";
GRANT DELETE ON user_permissions, marketing_campaign_recipients, rewards, apple_wallet_devices,
    apple_wallet_registrations, wallet_update_jobs TO :"runtime_role";
GRANT USAGE ON SEQUENCE wallet_update_tag_seq TO :"runtime_role";
GRANT SELECT, INSERT, UPDATE, DELETE ON email_change_challenges TO :"runtime_role";
GRANT SELECT, INSERT, UPDATE ON branch_card_designs TO :"runtime_role";
GRANT SELECT, INSERT ON customer_marketing_consent TO :"runtime_role";
GRANT UPDATE (withdrawn_at) ON customer_marketing_consent TO :"runtime_role";

GRANT SELECT, INSERT, UPDATE ON loyalty_products, marketing_birthday_schedules, marketing_reactivation_schedules TO :"runtime_role";

COMMIT;
