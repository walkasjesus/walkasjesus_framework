import uuid

from django.db import migrations, models


def assign_public_ids(apps, schema_editor):
    media = apps.get_model('commandments_app', 'LawOfMessiahDrawing')
    for item in media.objects.using(schema_editor.connection.alias).filter(public_id__isnull=True).iterator():
        item.public_id = uuid.uuid4()
        item.save(update_fields=['public_id'], using=schema_editor.connection.alias)


class Migration(migrations.Migration):

    dependencies = [
        ('commandments_app', '0040_numbering_evidence'),
    ]

    operations = [
        migrations.AddField(
            model_name='lawofmessiahdrawing',
            name='public_id',
            field=models.UUIDField(editable=False, null=True),
        ),
        migrations.RunPython(assign_public_ids, migrations.RunPython.noop),
        migrations.AlterField(
            model_name='lawofmessiahdrawing',
            name='public_id',
            field=models.UUIDField(default=uuid.uuid4, editable=False, unique=True),
        ),
    ]
