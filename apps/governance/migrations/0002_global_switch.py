from django.db import migrations


def initialize(apps, schema_editor):
    # The switch is an emergency stop. An open switch grants no spending or action authority.
    apps.get_model("governance", "SafetySwitch").objects.get_or_create(
        key="global", defaults={"stopped": False, "changed_by": "service:migration"}
    )


class Migration(migrations.Migration):
    dependencies = [("governance", "0001_initial")]
    operations = [migrations.RunPython(initialize, migrations.RunPython.noop)]
