from django.db import migrations, models
import django.utils.timezone
from app.fields import EncryptedJSONField


class Migration(migrations.Migration):
    dependencies = [('accounts', '0026_official_shares')]
    operations = [migrations.CreateModel(name='OfficialShareWithdrawal', fields=[
        ('share_id', models.CharField(max_length=36, primary_key=True, serialize=False)),
        ('credentials', EncryptedJSONField(default=dict)),
        ('retry_at', models.DateTimeField(default=django.utils.timezone.now)),
    ])]
