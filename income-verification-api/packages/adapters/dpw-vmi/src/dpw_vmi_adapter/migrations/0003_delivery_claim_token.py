from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("dpw_vmi_adapter", "0002_worker_state")]

    operations = [
        migrations.AddField(
            model_name="dpwvmidocumentdelivery",
            name="claim_token",
            field=models.UUIDField(blank=True, null=True),
        ),
    ]
