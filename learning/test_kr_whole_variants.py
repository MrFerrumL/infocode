from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from .models import KrDraft, Task, Topic, Variant
from .services import create_variant
from .test_kr_drafts import make_bank


@override_settings(KR_API_TOKEN='secret', KR_PUBLIC_URL='/kr')
class WholeVariantsIntoAKrTests(TestCase):
    """Whole variants of the teacher's catalogue go into a КР draft as they are, and the teacher can put variants together by hand."""

    def setUp(self):
        users = get_user_model()
        self.teacher = users.objects.create_user('olga', password='x', is_staff=True)
        self.other = users.objects.create_user('ivan', password='x', is_staff=True)
        self.bank = make_bank(numbers=(5, 8, 17), per_number=6)
        ids = lambda *tasks: ' '.join(str(t.pk) for t in tasks)  # noqa: E731
        self.mine = create_variant(creator=self.teacher, title='Мой вариант 1', topics=[], task_ids=ids(self.bank[5][0], self.bank[8][0], self.bank[17][0]),
                                   published=True)
        self.second = create_variant(creator=self.teacher, title='Мой вариант 2', topics=[], task_ids=ids(self.bank[5][1], self.bank[8][1]), published=True)
        self.theirs = create_variant(creator=self.other, title='Чужой вариант', topics=[], task_ids=ids(self.bank[5][2]), published=False)
        self.client.force_login(self.teacher)

    def draft(self, variants):
        session = self.client.session
        session['kr_draft'] = {'subject': 'inf', 'title': 'КР', 'group': '', 'duration': 45, 'level': '', 'source': '', 'year': '', 'variants': variants}
        session.save()

    def add(self, *pks, ajax=False):
        extra = {'HTTP_X_REQUESTED_WITH': 'XMLHttpRequest'} if ajax else {}
        return self.client.post('/teacher/kr/draft/', {'action': 'add_variant', 'variant': [str(p) for p in pks]}, **extra)

    def test_a_whole_variant_becomes_a_variant_of_the_kr_in_its_order(self):
        self.draft([[self.bank[5][5].pk]])
        self.add(self.mine.pk)
        variants = self.client.session['kr_draft']['variants']
        self.assertEqual(variants[1], [self.bank[5][0].pk, self.bank[8][0].pk, self.bank[17][0].pk])
        self.assertEqual(variants[0], [self.bank[5][5].pk])  # the first one is untouched
        self.assertContains(self.client.get('/teacher/kr/draft/'), 'Вариант 2')

    def test_several_variants_at_once(self):
        self.draft([[self.bank[5][5].pk]])
        self.add(self.mine.pk, self.second.pk)
        self.assertEqual(len(self.client.session['kr_draft']['variants']), 3)

    def test_empty_variants_are_filled_before_new_ones_are_added(self):
        self.draft([[], [], []])  # the «by hand» start: empty variants waiting for tasks
        self.add(self.mine.pk)
        variants = self.client.session['kr_draft']['variants']
        self.assertEqual((len(variants), variants[0]), (3, [self.bank[5][0].pk, self.bank[8][0].pk, self.bank[17][0].pk]))
        self.add(self.second.pk)
        self.assertEqual(len(self.client.session['kr_draft']['variants']), 3)
        self.assertEqual(self.client.session['kr_draft']['variants'][1], [self.bank[5][1].pk, self.bank[8][1].pk])

    def test_tasks_without_an_answer_are_left_out_and_the_teacher_is_told(self):
        Task.objects.filter(pk=self.bank[8][0].pk).update(answer='')
        self.draft([[]])
        page = self.add(self.mine.pk, ajax=False)
        self.assertEqual(self.client.session['kr_draft']['variants'][0], [self.bank[5][0].pk, self.bank[17][0].pk])
        self.assertContains(self.client.get('/teacher/kr/draft/'), 'без ответа')

    def test_somebody_elses_unpublished_variant_and_a_wrong_id_add_nothing(self):
        self.draft([[self.bank[5][5].pk]])
        reply = self.add(self.theirs.pk, 999999, ajax=True)
        self.assertFalse(reply.json()['ok'])
        self.assertEqual(len(self.client.session['kr_draft']['variants']), 1)

    def test_the_limit_of_variants_is_kept(self):
        self.draft([[self.bank[5][5].pk]] * 30)
        self.assertFalse(self.add(self.mine.pk, ajax=True).json()['ok'])
        self.assertEqual(len(self.client.session['kr_draft']['variants']), 30)

    def test_the_list_of_variants_for_the_dialog_has_a_search_and_my_variants_only(self):
        self.draft([[]])
        page = self.client.get('/teacher/kr/variants/?subject=inf').content.decode()
        self.assertIn('Мой вариант 1', page)
        self.assertIn('Мой вариант 2', page)
        self.assertNotIn('Чужой вариант', page)
        found = self.client.get('/teacher/kr/variants/?subject=inf&q=вариант 2').content.decode()
        self.assertIn('Мой вариант 2', found)
        self.assertNotIn('Мой вариант 1', found)
        self.assertIn('3 задач', page)

    def test_the_picker_dialog_is_on_the_draft_page(self):
        self.draft([[]])
        page = self.client.get('/teacher/kr/draft/')
        self.assertContains(page, 'data-variants-dialog')
        self.assertContains(page, 'Добавить вариант целиком')

    def test_a_variant_page_sends_the_variant_to_a_draft_as_it_is(self):
        self.assertContains(self.client.get(f'/variants/{self.mine.pk}/'), 'В КР целиком')
        reply = self.client.post(f'/variants/{self.mine.pk}/to-kr/')
        self.assertRedirects(reply, '/teacher/kr/draft/', fetch_redirect_response=False)
        draft = self.client.session['kr_draft']
        self.assertEqual((draft['title'], draft['subject'], draft['variants']),
                         ('Мой вариант 1', 'inf', [[self.bank[5][0].pk, self.bank[8][0].pk, self.bank[17][0].pk]]))
        self.client.post(f'/variants/{self.second.pk}/to-kr/')  # the next one joins the same draft as one more variant
        self.assertEqual(len(self.client.session['kr_draft']['variants']), 2)
        self.assertEqual(KrDraft.objects.count(), 1)

    def test_only_teachers_and_only_visible_variants(self):
        pupil = get_user_model().objects.create_user('pupil', password='x')
        self.client.force_login(pupil)
        self.assertEqual(self.client.post(f'/variants/{self.mine.pk}/to-kr/').status_code, 302)
        self.assertNotIn('kr_draft', self.client.session)
        self.client.force_login(self.teacher)
        self.assertEqual(self.client.post(f'/variants/{self.theirs.pk}/to-kr/').status_code, 404)
