from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('accounts', '0023_shared_snapshots')]
    operations = [
        migrations.AddField(model_name='user', name='allow_sharing',
                            field=models.BooleanField(default=True, verbose_name='允许创建分享链接')),
    ]
