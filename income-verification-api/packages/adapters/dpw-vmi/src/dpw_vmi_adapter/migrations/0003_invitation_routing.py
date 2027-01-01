"""Store invitation ownership and confirmation-code routing."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("dpw_vmi_adapter", "0002_worker_state"),
    ]

    operations = [
        migrations.CreateModel(
            name="DpwVmiInvitation",
            fields=[
                (
                    "verification_id",
                    models.UUIDField(primary_key=True, serialize=False),
                ),
                ("program_id", models.TextField()),
            ],
        ),
        migrations.CreateModel(
            name="DpwVmiReportRouting",
            fields=[
                (
                    "confirmation_code",
                    models.TextField(primary_key=True, serialize=False),
                ),
                ("program_id", models.TextField()),
            ],
        ),
    ]
