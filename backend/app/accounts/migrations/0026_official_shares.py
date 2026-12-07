from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('accounts', '0025_modelaccessconfig')]
    operations = [
        migrations.AddField('sharedsnapshot', 'official_share_id', models.CharField(max_length=36, null=True, blank=True, unique=True)),
        migrations.AddField('sharedsnapshot', 'official_cleanup_pending', models.BooleanField(default=False)),
        migrations.AddField('sharedsnapshot', 'official_retry_at', models.DateTimeField(null=True, blank=True)),
    ]
