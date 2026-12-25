from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("accounts", "0027_official_share_withdrawals")]
    operations = [migrations.AddField(
        model_name="user", name="unified_model_limits", field=models.JSONField(default=dict),
    )]
