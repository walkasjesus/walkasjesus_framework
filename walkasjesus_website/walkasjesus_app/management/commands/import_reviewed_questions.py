import json
import re
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from walkasjesus_app.models import Commandment, Question


class Command(BaseCommand):
    help = 'Import published questions and reviewed translations from a JSON export.'

    def add_arguments(self, parser):
        parser.add_argument('source')
        parser.add_argument('--update-existing', action='store_true',
                            help='Replace conflicting reviewed translations after explicit review.')

    @transaction.atomic
    def handle(self, *args, **options):
        try:
            data = json.loads(Path(options['source']).read_text(encoding='utf-8'))
        except (OSError, ValueError, UnicodeDecodeError) as error:
            raise CommandError('Could not read the reviewed question export.') from error
        if (not isinstance(data, dict) or set(data) != {'version', 'questions'} or
                type(data['version']) is not int or data['version'] != 1 or not isinstance(data['questions'], list)):
            raise CommandError('Invalid reviewed question export.')
        seen = set()
        for item in data['questions']:
            if (not isinstance(item, dict) or set(item) != {'step_id', 'text', 'translations'} or
                    type(item['step_id']) is not int or not 1 <= item['step_id'] <= 77 or
                    not isinstance(item['text'], str) or not item['text'].strip() or
                    item['text'] != item['text'].strip() or len(item['text']) > 256 or
                    not isinstance(item['translations'], dict) or item['translations'].get('en') != item['text']):
                raise CommandError('Invalid reviewed question.')
            if any(not isinstance(code, str) or not re.fullmatch(r'[a-z]{2,3}(?:-[a-z0-9]{2,4})?', code) or
                   not isinstance(value, str) or not value.strip() or value != value.strip() or len(value) > 256
                   for code, value in item['translations'].items()):
                raise CommandError('Invalid reviewed question translation.')
            if not {code for code, _ in settings.LANGUAGES} <= set(item['translations']):
                raise CommandError('A reviewed question is missing an enabled language.')
            identity = (item['step_id'], item['text'])
            if identity in seen:
                raise CommandError('Duplicate reviewed question.')
            seen.add(identity)
            if not Commandment.objects.filter(pk=item['step_id']).exists():
                raise CommandError('A reviewed question references a missing step.')
            question, created = Question.objects.get_or_create(
                commandment_id=item['step_id'], text=item['text'],
                defaults={'reviewed_translations': item['translations']},
            )
            if not created:
                if (question.reviewed_translations and question.reviewed_translations != item['translations'] and
                        not options['update_existing']):
                    raise CommandError('A reviewed question has conflicting translations.')
                if question.reviewed_translations != item['translations']:
                    question.reviewed_translations = item['translations']
                    question.save(update_fields=['reviewed_translations'])
        self.stdout.write(f'Imported {len(seen)} reviewed questions.')
