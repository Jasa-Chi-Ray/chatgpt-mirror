from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("accounts", "0021_admin_target_security")]

    operations = [
        migrations.AddField(
            model_name="user",
            name="allow_personal_automation",
            field=models.BooleanField(default=True, verbose_name="允许个人自动化链接"),
        ),
    ]
