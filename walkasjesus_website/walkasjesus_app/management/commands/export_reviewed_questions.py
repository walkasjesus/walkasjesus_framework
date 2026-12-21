import json

from django.core.management.base import BaseCommand

from walkasjesus_app.models import Question


class Command(BaseCommand):
    help = 'Export published questions with database-reviewed translations as JSON.'

    def handle(self, *args, **options):
        questions = []
        for question in Question.objects.filter(commandment__isnull=False).order_by('commandment_id', 'id'):
            translations = question.current_reviewed_translations
            if translations:
                questions.append({'step_id': question.commandment_id, 'text': translations['en'],
                                  'translations': translations})
        self.stdout.write(json.dumps({'version': 1, 'questions': questions}, ensure_ascii=False, indent=2))
