from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("governance", "0002_global_switch")]
    operations = [
        migrations.RunSQL(
            """
        CREATE FUNCTION raos_protect_active_policy() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF OLD.status = 'activated' THEN
                RAISE EXCEPTION 'immutable_policy' USING ERRCODE = '23514';
            END IF;
            IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
            RETURN NEW;
        END
        $$;
        CREATE TRIGGER raos_policy_history BEFORE UPDATE OR DELETE ON governance_policyversion
        FOR EACH ROW EXECUTE FUNCTION raos_protect_active_policy();
        """,
            "DROP TRIGGER raos_policy_history ON governance_policyversion; DROP FUNCTION raos_protect_active_policy();",
        )
    ]
