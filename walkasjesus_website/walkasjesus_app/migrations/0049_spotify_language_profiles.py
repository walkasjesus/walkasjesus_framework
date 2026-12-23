from django.db import migrations, models
from django.db.models import F


def preserve_legacy_playlists(apps, schema_editor):
    playlist = apps.get_model('commandments_app', 'SpotifyStepPlaylist')
    playlist.objects.using(schema_editor.connection.alias).update(step_id=F('id'))


class Migration(migrations.Migration):
    dependencies = [
        ('commandments_app', '0048_spotify_music'),
    ]

    operations = [
        migrations.AddField(
            model_name='spotifyconnection', name='language',
            field=models.CharField(default='en', max_length=16, unique=True),
        ),
        migrations.AddField(
            model_name='spotifyconnection', name='client_id',
            field=models.CharField(blank=True, max_length=128),
        ),
        migrations.RenameField(model_name='spotifystepplaylist', old_name='step_id', new_name='id'),
        migrations.AlterField(
            model_name='spotifystepplaylist', name='id',
            field=models.AutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID'),
        ),
        migrations.AddField(
            model_name='spotifystepplaylist', name='step_id',
            field=models.PositiveSmallIntegerField(null=True),
        ),
        migrations.AddField(
            model_name='spotifystepplaylist', name='language',
            field=models.CharField(default='legacy', max_length=16),
            preserve_default=False,
        ),
        migrations.RunPython(preserve_legacy_playlists),
        migrations.AlterField(
            model_name='spotifystepplaylist', name='step_id',
            field=models.PositiveSmallIntegerField(),
        ),
        migrations.AlterField(
            model_name='spotifystepplaylist', name='language',
            field=models.CharField(default='en', max_length=16),
        ),
        migrations.AddConstraint(
            model_name='spotifystepplaylist',
            constraint=models.UniqueConstraint(fields=('step_id', 'language'), name='spotify_step_language_unique'),
        ),
    ]
