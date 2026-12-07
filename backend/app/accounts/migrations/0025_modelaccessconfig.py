from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("accounts", "0024_user_allow_sharing")]
    operations = [migrations.CreateModel(
        name="ModelAccessConfig",
        fields=[
            ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
            ("mode", models.CharField(choices=[("account", "分账号限制"), ("total", "总限制")], default="account", max_length=12)),
            ("revision", models.CharField(default="legacy", max_length=32)),
        ],
    )]
