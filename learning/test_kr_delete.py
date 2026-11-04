from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from . import kr_client

NOW = '2026-11-04T10:00:00+03:00'


def test_row(writing=0):
    return {'id': 7, 'title': 'КР «Пробная»', 'group': '', 'subject': 'inf', 'duration': 45, 'variants': 2, 'tasks': 3, 'created_at': NOW,
            'sessions': [{'code': 'AB12CD', 'closed': False, 'created_at': NOW, 'join': '/kr/s/AB12CD/', 'waiting': 1, 'writing': writing, 'finished': 2}]}


@override_settings(KR_API_TOKEN='secret', KR_PUBLIC_URL='/kr')
class DeleteKrTests(TestCase):
    """A КР can be deleted from «Мои КР»: with a warning about what goes with it, and not while a pupil writes it."""

    def setUp(self):
        self.teacher = get_user_model().objects.create_user('olga', password='x', is_staff=True)
        self.client.force_login(self.teacher)

    def page(self, rows):
        with patch.object(kr_client, 'tests_of', return_value=rows):
            return self.client.get('/teacher/kr/')

    def test_the_button_warns_about_what_goes_and_waits_for_the_pupils(self):
        page = self.page([test_row()])
        self.assertContains(page, 'action="/teacher/kr/delete/"')
        self.assertContains(page, 'результаты учеников (3)')  # one waiting and two finished
        self.assertContains(page, 'Это нельзя отменить')
        self.assertNotContains(page, 'Эту КР сейчас пишут')
        import re
        question = re.search(r'onsubmit="return confirm\(.Удалить КР[^"]*"', page.content.decode()).group(0)
        self.assertNotIn(chr(10), question)  # a line break inside the JavaScript string would break the question and the form would go without it
        busy = self.page([test_row(writing=2)])
        self.assertContains(busy, 'Эту КР сейчас пишут')  # the button is disabled while somebody writes

    def test_deleting_asks_the_platform_and_says_what_happened(self):
        with patch.object(kr_client, 'tests_of', return_value=[test_row()]), patch.object(kr_client, 'delete', return_value={'deleted': 7}) as gone:
            reply = self.client.post('/teacher/kr/delete/', {'test': '7'})
            self.assertRedirects(reply, '/teacher/kr/', fetch_redirect_response=False)
            self.assertEqual(gone.call_args.args[1], 7)
            self.assertContains(self.client.get('/teacher/kr/'), 'КР «КР «Пробная»» удалена')
        with patch.object(kr_client, 'tests_of', return_value=[test_row()]), patch.object(kr_client, 'delete', side_effect=kr_client.KrError('Эту КР сейчас пишут.')):
            self.client.post('/teacher/kr/delete/', {'test': '7'})
            self.assertContains(self.client.get('/teacher/kr/'), 'Эту КР сейчас пишут.')

    def test_only_a_teacher_and_only_by_post(self):
        self.assertEqual(self.client.get('/teacher/kr/delete/').status_code, 405)
        self.client.force_login(get_user_model().objects.create_user('pupil', password='x'))
        with patch.object(kr_client, 'delete') as gone:
            self.client.post('/teacher/kr/delete/', {'test': '7'})
            gone.assert_not_called()
