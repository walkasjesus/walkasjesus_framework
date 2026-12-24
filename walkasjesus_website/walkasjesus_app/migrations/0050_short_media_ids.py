from django.core.validators import RegexValidator
from django.db import migrations, models
from django.utils.crypto import get_random_string
import walkasjesus_app.models.law_of_messiah_media


def assign_short_ids(apps, schema_editor):
    media = apps.get_model('commandments_app', 'LawOfMessiahDrawing')
    using = schema_editor.connection.alias
    used = set()
    for item in media.objects.using(using).all().iterator():
        identity = get_random_string(10, allowed_chars='abcdefghijklmnopqrstuvwxyz0123456789')
        while identity in used:
            identity = get_random_string(10, allowed_chars='abcdefghijklmnopqrstuvwxyz0123456789')
        used.add(identity)
        item.short_public_id = identity
        item.save(using=using, update_fields=['short_public_id'])


class Migration(migrations.Migration):

    dependencies = [
        ('commandments_app', '0049_spotify_language_profiles'),
    ]

    operations = [
        migrations.AddField(
            model_name='lawofmessiahdrawing',
            name='short_public_id',
            field=models.CharField(max_length=10, null=True, editable=False),
        ),
        migrations.RunPython(assign_short_ids),
        migrations.RemoveField(model_name='lawofmessiahdrawing', name='public_id'),
        migrations.RenameField(
            model_name='lawofmessiahdrawing', old_name='short_public_id', new_name='public_id',
        ),
        migrations.AlterField(
            model_name='lawofmessiahdrawing',
            name='public_id',
            field=models.CharField(
                default=walkasjesus_app.models.law_of_messiah_media.new_media_id,
                editable=False, max_length=10, unique=True,
                validators=[RegexValidator('^[a-z0-9]{10}$')],
            ),
        ),
    ]
