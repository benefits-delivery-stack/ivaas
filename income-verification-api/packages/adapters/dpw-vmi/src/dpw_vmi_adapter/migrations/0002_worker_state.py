from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("dpw_vmi_adapter", "0001_initial")]

    operations = [
        migrations.AddField(
            model_name="dpwvmidocumentdelivery",
            name="file_attempts",
            field=models.PositiveIntegerField(default=0),
        ),
        migrations.AddField(
            model_name="dpwvmidocumentdelivery",
            name="webhook_attempts",
            field=models.PositiveIntegerField(default=0),
        ),
        migrations.AddField(
            model_name="dpwvmidocumentdelivery",
            name="next_attempt_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="dpwvmidocumentdelivery",
            name="file_copied_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="dpwvmidocumentdelivery",
            name="delivered_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="dpwvmidocumentdelivery",
            name="last_error_category",
            field=models.CharField(blank=True, max_length=40),
        ),
        migrations.AddField(
            model_name="dpwvmidocumentdelivery",
            name="last_error_status",
            field=models.CharField(blank=True, max_length=20),
        ),
        migrations.AddIndex(
            model_name="dpwvmidocumentdelivery",
            index=models.Index(
                fields=["status", "next_attempt_at"], name="dpw_vmi_delivery_due_idx"
            ),
        ),
    ]
