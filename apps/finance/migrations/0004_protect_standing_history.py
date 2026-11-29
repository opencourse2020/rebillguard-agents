from django.db import migrations

TABLES = (
    "standingmandate",
    "mandateclosure",
    "mandatetask",
    "countattempt",
    "tokencountevidence",
    "standingdecision",
)


class Migration(migrations.Migration):
    dependencies = [
        ("finance", "0003_mandateclosure_standingdecision_standingmandate_and_more")
    ]
    operations = [
        migrations.RunSQL(
            """
        CREATE FUNCTION raos_keep_standing_history() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'immutable_standing_history' USING ERRCODE='23514';
        END
        $$;
        """
            + "\n".join(
                f"CREATE TRIGGER standing_history BEFORE UPDATE OR DELETE ON finance_{table} FOR EACH ROW EXECUTE FUNCTION raos_keep_standing_history();"
                for table in TABLES
            ),
            "\n".join(
                f"DROP TRIGGER standing_history ON finance_{table};" for table in TABLES
            )
            + "\nDROP FUNCTION raos_keep_standing_history();",
        )
    ]
