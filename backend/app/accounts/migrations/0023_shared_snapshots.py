import uuid
from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion
import app.fields


class Migration(migrations.Migration):
    dependencies = [("accounts", "0022_user_allow_personal_automation")]
    operations = [
        migrations.CreateModel(name="SharedSnapshot", fields=[
            ("id", models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False, serialize=False)),
            ("token_hash", models.CharField(max_length=64, unique=True, editable=False)),
            ("token", app.fields.EncryptedTextField()),
            ("title", models.CharField(max_length=300)),
            ("source_conversation", models.CharField(max_length=128)),
            ("public_prefix", models.CharField(max_length=128, blank=True)),
            ("content", app.fields.EncryptedJSONField(default=dict)),
            ("created_at", models.DateTimeField(auto_now_add=True)),
            ("expires_at", models.DateTimeField(db_index=True)),
            ("revoked_at", models.DateTimeField(null=True, blank=True)),
            ("owner", models.ForeignKey(to=settings.AUTH_USER_MODEL, related_name="shared_snapshots", on_delete=django.db.models.deletion.CASCADE)),
        ]),
        migrations.CreateModel(name="SharedSnapshotAsset", fields=[
            ("id", models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False, serialize=False)),
            ("filename", models.CharField(max_length=255)),
            ("content_type", models.CharField(max_length=100)),
            ("content", app.fields.EncryptedTextField()),
            ("size_bytes", models.PositiveIntegerField()),
            ("snapshot", models.ForeignKey(to="accounts.sharedsnapshot", related_name="assets", on_delete=django.db.models.deletion.CASCADE)),
        ]),
    ]
