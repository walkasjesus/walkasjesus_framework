from django import template

from walkasjesus_app.lib.song_services import song_section


register = template.Library()


@register.simple_tag
def music_section(items, step=None, media_type='song'):
    return song_section(items, step, media_type)
