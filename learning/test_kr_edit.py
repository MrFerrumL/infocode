from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from . import kr_client
from .models import KrDraft, Task
from .test_kr_drafts import make_bank


@override_settings(KR_API_TOKEN='secret', KR_PUBLIC_URL='/kr')
class EditKrTests(TestCase):
    """A КР that was already made is changed in place from the draft editor: its codes stay, no new КР appears."""

    def setUp(self):
        self.teacher = get_user_model().objects.create_user('olga', password='x', is_staff=True)
        self.client.force_login(self.teacher)
        make_bank(numbers=(5,))
        ids = [t.pk for t in Task.objects.filter(topic__number=5)[:3]]
        self.source = {'title': 'Старая КР', 'group': 'А', 'subject': 'inf', 'duration': 60, 'variants': [ids[:2], ids[1:3]]}

    def open(self):
        with patch.object(kr_client, 'variants_of', return_value=self.source):
            return self.client.post('/teacher/kr/edit/', {'test': '9'})

    def send(self, **extra):
        return self.client.post('/teacher/kr/draft/', {'action': 'send', 'title': 'Новая КР', 'group': 'Б', 'duration': '90', **extra})

    def test_the_kr_opens_in_the_editor_under_its_own_name(self):
        self.assertRedirects(self.open(), '/teacher/kr/draft/', fetch_redirect_response=False)
        row = KrDraft.objects.get()
        self.assertEqual((row.title, row.data['edit_test'], row.data['variants']), ('Старая КР', 9, self.source['variants']))  # not «(копия)»
        page = self.client.get('/teacher/kr/draft/')
        self.assertContains(page, 'Сохранить изменения в КР')
        self.assertContains(page, 'Вы изменяете уже созданную КР')
        self.assertNotContains(page, 'Отправить в КР и открыть')

    def test_only_the_name_group_and_time_go_when_the_tasks_were_not_touched(self):
        self.open()
        with patch.object(kr_client, 'update', return_value={'test': {'title': 'Новая КР'}}) as update, patch.object(kr_client, 'create') as create:
            reply = self.send()
        self.assertRedirects(reply, '/teacher/kr/', fetch_redirect_response=False)
        create.assert_not_called()  # no new КР
        self.assertEqual((update.call_args.args[1], update.call_args.kwargs), (9, {'title': 'Новая КР', 'group': 'Б', 'duration': 90, 'exact': None}))
        self.assertEqual(KrDraft.objects.count(), 0)
        with patch.object(kr_client, 'tests_of', return_value=[]):
            self.assertContains(self.client.get('/teacher/kr/'), 'коды для учеников остались прежними')

    def test_changed_tasks_are_sent_too(self):
        self.open()
        self.client.post('/teacher/kr/draft/', {'action': 'remove', 'v': '0', 'i': '0'})
        with patch.object(kr_client, 'update', return_value={'test': {'title': 'Новая КР'}}) as update:
            self.send()
        self.assertEqual(update.call_args.kwargs['exact'], [[self.source['variants'][0][1]], self.source['variants'][1]])

    def test_a_refusal_of_the_platform_keeps_the_draft_and_says_why(self):
        self.open()
        with patch.object(kr_client, 'update', side_effect=kr_client.KrError('Эту КР уже писали или пишут: задачи в ней изменить нельзя.')):
            self.send()
        self.assertEqual(KrDraft.objects.count(), 1)  # nothing is lost
        self.assertContains(self.client.get('/teacher/kr/draft/'), 'уже писали или пишут')

    def test_the_button_is_on_every_kr_and_a_missing_one_is_reported(self):
        row = {'id': 9, 'title': 'Старая КР', 'group': '', 'subject': 'inf', 'duration': 45, 'variants': 2, 'tasks': 3, 'created_at': '2026-11-04T10:00:00+03:00', 'sessions': []}
        with patch.object(kr_client, 'tests_of', return_value=[row]):
            self.assertContains(self.client.get('/teacher/kr/'), 'action="/teacher/kr/edit/"')
        with patch.object(kr_client, 'variants_of', side_effect=kr_client.KrError('Такой КР нет.')):
            self.assertRedirects(self.client.post('/teacher/kr/edit/', {'test': '9'}), '/teacher/kr/', fetch_redirect_response=False)
        self.assertEqual(KrDraft.objects.count(), 0)
