from django.db import migrations, models
import app.fields


class Migration(migrations.Migration):
    dependencies = [("accounts", "0028_user_unified_model_limits")]
    operations = [migrations.CreateModel(
        name="ModelProviderConfig",
        fields=[
            ("id", models.PositiveSmallIntegerField(default=1, editable=False, primary_key=True, serialize=False)),
            ("providers", app.fields.EncryptedJSONField(default=list)),
            ("routing", models.JSONField(default=dict)),
            ("revision", models.CharField(default="initial", max_length=64)),
        ],
    )]
