import json
from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase, override_settings
from . import kr_client
from .kr_api import level_value, levels_asked, levels_of, levels_title
from .models import Task, Topic


class LevelValueTests(SimpleTestCase):
    """«Уровень задач» can hold several difficulty levels: 'easy,hard', a list or one old-style code."""

    def test_codes_are_read_in_the_order_of_the_scale_without_unknown_ones(self):
        self.assertEqual(levels_of('hard,easy'), ['easy', 'hard'])
        self.assertEqual(levels_of(['medium', 'medium', 'nonsense', ' ege ']), ['medium', 'ege'])
        self.assertEqual(levels_of('hard'), ['hard'])  # the old single value
        self.assertEqual((levels_of(''), levels_of(None), levels_of([])), ([], [], []))

    def test_value_and_title_for_drafts_and_pages(self):
        self.assertEqual(level_value(['medium', 'easy']), 'easy,medium')
        self.assertEqual(level_value(''), '')
        self.assertEqual(levels_title('easy,medium'), 'Простой, Средний')
        self.assertEqual(levels_title('hard'), 'Сложный')
        self.assertEqual(levels_title(''), 'любой')
        self.assertEqual(levels_title('easy,hard', quote=True), '«Простой», «Сложный»')

    def test_a_request_with_a_strange_level_is_refused_not_guessed(self):
        self.assertEqual(levels_asked('easy, hard'), ['easy', 'hard'])
        with self.assertRaises(ValueError):
            levels_asked({'a': 1})


@override_settings(KR_API_TOKEN='secret-token')
class ApiLevelsTests(TestCase):
    """The bank API keeps tasks of every asked level."""

    def setUp(self):
        topic = Topic.objects.create(number=8, title='Комбинаторика')
        self.by_level = {code: [Task.objects.create(topic=topic, title=f'{code}{i}', statement='Условие', answer='1', difficulty=code)
                                for i in range(2)] for code in ('easy', 'medium', 'hard')}
        self.auth = {'HTTP_AUTHORIZATION': 'Bearer secret-token'}

    def post(self, level, variants=2):
        return self.client.post('/api/kr/compose/', json.dumps({'subject': 'inf', 'variants': variants, 'level': level,
                                                               'numbers': [{'number': 8, 'count': 2}]}),
                                content_type='application/json', **self.auth)

    def ids(self, reply):
        return {t['id'] for v in reply.json()['variants'] for t in v}

    def test_two_levels_as_text_or_list(self):
        wanted = {t.pk for code in ('easy', 'hard') for t in self.by_level[code]}
        self.assertEqual(self.ids(self.post('easy,hard')), wanted)  # 2 variants x 2 tasks = every task of both levels
        self.assertEqual(self.ids(self.post(['easy', 'hard'])), wanted)
        self.assertTrue(self.ids(self.post('easy,hard', variants=1)) <= wanted)

    def test_all_tasks_of_both_levels_are_used_when_they_are_just_enough(self):
        wanted = {t.pk for code in ('medium', 'hard') for t in self.by_level[code]}
        self.assertEqual(self.ids(self.post('medium,hard')), wanted)

    def test_shortage_names_the_levels(self):
        reply = self.post('easy,medium', variants=3)
        self.assertEqual(reply.status_code, 400)
        self.assertIn('уровней «Простой», «Средний»', reply.json()['error'])
        self.assertIn('уровня «Сложный»', self.post('hard', variants=3).json()['error'])

    def test_unknown_level_is_refused(self):
        self.assertEqual(self.post('easy,wrong').status_code, 400)
        self.assertEqual(self.post({'x': 1}).status_code, 400)


@override_settings(KR_API_TOKEN='secret', KR_PUBLIC_URL='/kr')
class TeacherLevelsTests(TestCase):
    """The КР builder, the pickers and «Похожие варианты» take several levels at once."""

    def setUp(self):
        self.teacher = get_user_model().objects.create_user('olga', password='x', is_staff=True)
        self.client.force_login(self.teacher)
        topic = Topic.objects.create(number=5, title='№ 5')
        self.by_level = {code: [Task.objects.create(topic=topic, title=f'{code}{k}', statement=f'Условие {code}{k}', answer=str(k + 1),
                                                    published=True, in_catalog=True, difficulty=code) for k in range(3)]
                         for code in ('easy', 'medium', 'hard', 'ege')}

    def levels_in(self, ids):
        return set(Task.objects.filter(pk__in=ids).values_list('difficulty', flat=True))

    def test_the_builder_shows_a_tick_for_every_level(self):
        with patch.object(kr_client, 'tests_of', return_value=[]):
            page = self.client.get('/teacher/kr/')
        for code in ('easy', 'medium', 'hard', 'ege', 'grave'):
            self.assertContains(page, f'name="level" value="{code}"')
        self.assertContains(page, 'можно несколько')
        self.assertContains(page, 'data-filter-level')  # the picker's dropdown

    def test_the_builder_keeps_the_ticked_levels_in_the_draft(self):
        with patch.object(kr_client, 'tests_of', return_value=[]):
            reply = self.client.post('/teacher/kr/', {'subject': 'inf', 'title': 'КР', 'variants': '2', 'duration': '45',
                                                      'n5': '2', 'src5': 'bank', 'level': ['medium', 'easy']})
        self.assertRedirects(reply, '/teacher/kr/draft/', fetch_redirect_response=False)
        draft = self.client.session['kr_draft']
        self.assertEqual(draft['level'], 'easy,medium')
        self.assertEqual(self.levels_in(i for ids in draft['variants'] for i in ids) - {'easy', 'medium'}, set())
        self.assertContains(self.client.get('/teacher/kr/draft/'), 'уровень: Простой, Средний')

    def test_a_shortage_for_the_ticked_levels_is_explained(self):
        with patch.object(kr_client, 'tests_of', return_value=[]):
            page = self.client.post('/teacher/kr/', {'subject': 'inf', 'title': 'КР', 'variants': '5', 'duration': '45',
                                                     'n5': '2', 'src5': 'bank', 'level': ['easy', 'hard']})
        self.assertContains(page, 'уровней «Простой», «Сложный»')

    def test_an_old_draft_with_one_level_still_works(self):
        session = self.client.session
        session['kr_draft'] = {'subject': 'inf', 'title': 'Старый', 'group': '', 'duration': 45, 'level': 'hard', 'source': '', 'year': '',
                               'variants': [[self.by_level['hard'][0].pk]]}
        session.save()
        page = self.client.get('/teacher/kr/draft/')
        self.assertContains(page, 'уровень: Сложный')
        self.client.post('/teacher/kr/draft/', {'action': 'swap', 'v': '0', 'i': '0'})
        self.assertIn(self.client.session['kr_draft']['variants'][0][0], {t.pk for t in self.by_level['hard']})

    def test_the_draft_swaps_inside_the_chosen_levels(self):
        session = self.client.session
        session['kr_draft'] = {'subject': 'inf', 'title': 'КР', 'group': '', 'duration': 45, 'level': 'medium,hard', 'source': '', 'year': '',
                               'variants': [[self.by_level['medium'][0].pk]]}
        session.save()
        for _ in range(4):
            self.client.post('/teacher/kr/draft/', {'action': 'swap', 'v': '0', 'i': '0'})
            self.assertLessEqual(self.levels_in(self.client.session['kr_draft']['variants'][0]), {'medium', 'hard'})

    def test_the_picker_lists_tasks_of_all_ticked_levels(self):
        found = self.client.get('/teacher/kr/tasks/?subject=inf&number=5&level=easy,hard').content.decode()
        for task in self.by_level['easy'] + self.by_level['hard']:
            self.assertIn(f'data-task="{task.pk}"', found)
        for task in self.by_level['medium'] + self.by_level['ege']:
            self.assertNotIn(f'data-task="{task.pk}"', found)
        old = self.client.get('/teacher/kr/tasks/?subject=inf&number=5&level=ege').content.decode()  # one level as before
        self.assertIn(f'data-task="{self.by_level["ege"][0].pk}"', old)
        self.assertNotIn(f'data-task="{self.by_level["easy"][0].pk}"', old)

    def test_similar_variants_from_several_levels(self):
        from .services import create_variant
        variant = create_variant(creator=self.teacher, title='Вариант 7', topics=[], task_ids=str(self.by_level['easy'][0].pk), published=True)
        page = self.client.get(f'/variants/{variant.pk}/')
        self.assertContains(page, 'name="level" value="medium"')
        self.assertContains(page, 'можно несколько')
        reply = self.client.post(f'/variants/{variant.pk}/similar/', {'to': 'kr', 'count': '3', 'level': ['medium', 'hard']})
        self.assertRedirects(reply, '/teacher/kr/draft/', fetch_redirect_response=False)
        draft = self.client.session['kr_draft']
        self.assertEqual(draft['level'], 'medium,hard')
        chosen = [i for ids in draft['variants'] for i in ids]
        self.assertEqual(len(chosen), 3)
        self.assertLessEqual(self.levels_in(chosen), {'medium', 'hard'})

    def test_like_variant_in_the_draft_uses_the_draft_levels(self):
        session = self.client.session
        session['kr_draft'] = {'subject': 'inf', 'title': 'КР', 'group': '', 'duration': 45, 'level': 'hard,ege', 'source': '', 'year': '',
                               'variants': [[self.by_level['easy'][0].pk]]}
        session.save()
        self.client.post('/teacher/kr/draft/', {'action': 'like_variant', 'v': '0', 'count': '2'})
        variants = self.client.session['kr_draft']['variants']
        self.assertEqual(variants[0], [self.by_level['easy'][0].pk])
        self.assertLessEqual(self.levels_in(i for ids in variants[1:] for i in ids), {'hard', 'ege'})
        self.assertEqual(len(variants), 3)
