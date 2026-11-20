"""«КР без регистрации» in the teacher workspace: build a КР from the bank, get its code, open its live page."""
import random
import re
from copy import deepcopy
from urllib.parse import urljoin
from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Case, Count, Exists, IntegerField, OuterRef, Q, Value, When
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST
from django.utils.dateparse import parse_datetime
from . import kr_client, ocr, semantic_search
from .kr_api import (LEVELS, MAX_PER_NUMBER, MAX_VARIANTS, MAX_PICKED, SOURCES, ComposeError, available, by_source, by_year, from_bank,
                     level_value, levels_of, levels_title, pool, year_choices, year_title)
from .models import KrDraft, Task
from .exam_sources import OFFICIAL, apply as apply_source
from .sources import BANK_SORTS, bank_of, bank_order
from . import seventeen, word_search
from .similar_tasks import by_structure, by_vector
from .subjects import SUBJECTS, current as current_subject, using
from .task_generators import REGISTRY
from .views import staff_required, visible_variants

NUMBERS = {'inf': 27, 'phys': 26}
SOURCE_CHOICES = {'official': 'Все официальные (ЕГЭ)', **dict(Task.EXAM_SOURCES)}


def _int(value, default, low, high):
    try:
        return max(low, min(high, int(value)))
    except (TypeError, ValueError):
        return default


def absolute(request, path):
    """A full address on the test platform; its paths already carry its prefix (/kr/...)."""
    public = kr_client.pupils_url()
    if path.startswith('http'):
        return path
    if public.startswith('http'):
        return urljoin(public, path)
    return request.build_absolute_uri(path)


@staff_required
def teacher_kr(request):
    subject = request.POST.get('subject') or request.GET.get('subject') or current_subject()
    subject = subject if subject in NUMBERS else 'inf'
    counts = available(subject)
    # A link from the test platform («Собрать КР по слабым номерам») fills the form through the address.
    data = request.POST if request.method == 'POST' else request.GET
    form = {'title': data.get('title', 'Контрольная работа')[:160], 'group': data.get('group', '')[:120],
            'variants': _int(data.get('variants'), 4, 1, MAX_VARIANTS), 'duration': _int(data.get('duration'), 45, 5, 300),
            'level': level_value(data.getlist('level')),
            'source': data.get('source') if data.get('source') in SOURCE_CHOICES else '', 'year': _year(data.get('year'))}
    generators = set(REGISTRY) if subject == 'inf' else set()
    picked = [int(i) for i in request.POST.get('picked', '').split(',') if i.isdigit()][:MAX_PICKED]
    with using(subject):
        picked_numbers = dict(pool().filter(pk__in=picked).values_list('pk', 'topic__number'))
        # The bank by number, level and exam source: the page recounts «в банке N» when the level or source changes.
        bank = [list(row) for row in pool().order_by().values('topic__number', 'difficulty', 'exam_source', 'exam_year')
                .annotate(k=Count('pk')).values_list('topic__number', 'difficulty', 'exam_source', 'exam_year', 'k')]
        years = year_choices()
    rows = []
    for n in range(1, NUMBERS[subject] + 1):
        source = request.POST.get(f'src{n}', 'bank')
        source = source if source in ('bank', 'pick') or (source == 'generate' and n in generators) else 'bank'
        rows.append({'number': n, 'available': counts.get(n, 0), 'count': _int(data.get(f'n{n}'), 0, 0, MAX_PER_NUMBER),
                     'source': source, 'generator': n in generators, 'ids': [i for i in picked if picked_numbers.get(i) == n]})
    error = ''
    if request.method == 'POST' and kr_client.enabled():
        plan = [r for r in rows if r['count']]
        if request.POST.get('manual'):
            # By hand: the variants start empty and are filled in the editor; tasks picked in the catalogue go to variant 1.
            by_hand = sorted(dict.fromkeys(i for i in picked if i in picked_numbers), key=lambda i: (picked_numbers[i], picked.index(i)))
            _save_draft(request, {'subject': subject, 'title': form['title'], 'group': form['group'], 'duration': form['duration'],
                                  'level': form['level'], 'source': form['source'], 'year': form['year'],
                                  'variants': [by_hand] + [[] for _ in range(form['variants'] - 1)]})
            messages.info(request, (f'Выбранные задачи ({len(by_hand)}) лежат в варианте 1. ' if by_hand else 'Варианты пока пустые. ')
                          + 'Добавляйте задачи кнопкой «🔍 Из каталога» в каждом варианте'
                          + ('; или нажмите «Собрать по этому» в варианте 1, и остальные станут похожими на него.' if by_hand else '.'))
            return redirect('teacher_kr_draft')
        if not plan:
            error = 'Укажите, сколько задач взять хотя бы по одному номеру или нажмите «Собрать вручную».'
        else:
            try:
                variants = compose_draft(subject, plan, form['variants'], form['level'], form['source'], form['year'])
            except ComposeError as exc:
                error = str(exc)
            else:
                _save_draft(request, {'subject': subject, 'title': form['title'], 'group': form['group'], 'duration': form['duration'],
                                      'level': form['level'], 'source': form['source'], 'year': form['year'], 'variants': variants})
                return redirect('teacher_kr_draft')
    tests, unavailable = [], ''
    if kr_client.enabled():
        try:
            tests = kr_client.tests_of(request.user)
        except kr_client.KrError as exc:
            unavailable = str(exc)
    for test in tests:
        test['subject_title'] = SUBJECTS.get(test['subject'], {}).get('title', test['subject'])
        test['created'] = parse_datetime(test['created_at'])
        test['pupils'] = sum(s['waiting'] + s['writing'] + s['finished'] for s in test['sessions'])
        test['writing'] = sum(s['writing'] for s in test['sessions'])
        for session in test['sessions']:
            session['created'] = parse_datetime(session['created_at'])
            session['link'] = absolute(request, session['join'])
    return render(request, 'teacher/kr.html', {
        'subject_code': subject, 'subject_choices': [(code, SUBJECTS[code]['title']) for code in NUMBERS],
        'form': form, 'rows': rows, 'error': error, 'tests': tests, 'unavailable': unavailable,
        'enabled': kr_client.enabled(), 'pupils_url': absolute(request, kr_client.pupils_url()), 'new_code': request.GET.get('new', ''),
        'max_per_number': MAX_PER_NUMBER, 'max_variants': MAX_VARIANTS, 'picked': ','.join(map(str, picked)),
        'bank': {'rows': bank, 'official': sorted(OFFICIAL)}, 'bank_sorts': _bank_sorts(),
        'saved_drafts': _saved_drafts(request), 'open_draft': (request.session.get(DRAFT) or {}).get('saved_id'),
        'levels': LEVELS.items(), 'level_list': levels_of(form['level']), 'has_draft': bool(request.session.get(DRAFT)), 'source_choices': SOURCE_CHOICES.items(), 'year_choices': years,
        'tuple_choices': seventeen.CHOICES,
        'meaning_on': semantic_search.available(), 'photo_on': ocr.available(),
        'nav': 'teacher', 'workspace_section': 'works',
        'current_route': 'teacher_kr'})


@staff_required
def open_kr(request):
    """Sign the teacher in on the test platform and open the asked page there."""
    to = request.GET.get('to', '')
    if not re.fullmatch(r'(session:[A-Z0-9]{4,8}|results:[A-Z0-9]{4,8}|test:\d{1,9}|pupils)?', to):
        to = ''
    return redirect(kr_client.link(request.user, to))


@staff_required
def kr_tasks(request):
    """Catalogue tasks for the КР picker: by number, ID or words of the condition."""
    subject = request.GET.get('subject') if request.GET.get('subject') in NUMBERS else 'inf'
    number, query = request.GET.get('number', ''), request.GET.get('q', '').strip()[:1500]
    level, source, year = request.GET.get('level', ''), request.GET.get('source', ''), _year(request.GET.get('year'))
    meaning = request.GET.get('mode') == 'meaning' and semantic_search.available()
    with using(subject):
        tasks = pool().select_related('topic').order_by('-pk')
        if number.isdigit():
            tasks = tasks.filter(topic__number=int(number))
        if levels_of(level):
            tasks = tasks.filter(difficulty__in=levels_of(level))
        if source in SOURCE_CHOICES:
            tasks = by_source(tasks, source)
        tasks = by_year(tasks, year)
        pattern = request.GET.get('tuple', '')  # № 17: pairs, triples or quadruples (learning/seventeen.py)
        if pattern in seventeen.KINDS:
            tasks = tasks.filter(topic__number=17, subtopic=seventeen.SUBTOPICS[pattern])
        ranked = semantic_search.rank(query, tasks, limit=40) if query and meaning and not query.isdigit() else None
        if ranked is not None:
            # By meaning (words or a photo's text): the closest tasks first.
            order = Case(*[When(pk=pk, then=Value(i)) for i, pk in enumerate(ranked)], default=Value(len(ranked)), output_field=IntegerField())
            tasks = tasks.filter(pk__in=ranked).order_by(order)
        elif query.isdigit():
            tasks = tasks.filter(Q(pk=int(query)) | Q(external_id=int(query)))
        elif query:  # every word anywhere in the task, also in the words kept with a picture condition
            tasks = word_search.search(tasks, query)
        sort = request.GET.get('sort', '')
        if ranked is None and sort in BANK_SORTS:  # КЕГЭ or K. Polyakov in their own numbering, from the first task or the last
            tasks = tasks.filter(source_system=bank_of(sort)).order_by('topic__number', *bank_order(sort))
        page = Paginator(tasks, 8).get_page(request.GET.get('page'))
        cards = list(page.object_list.prefetch_related('content_blocks'))
    if request.GET.get('draft'):  # the draft's picker marks the tasks that are already in its variants
        taken = {}
        for number_of, ids in enumerate((request.session.get(DRAFT) or {}).get('variants', []), 1):
            for pk in ids:
                taken.setdefault(pk, []).append(number_of)
        for card in cards:
            card.in_variants = taken.get(card.pk, [])
    return render(request, 'teacher/kr_tasks.html', {'page': page, 'cards': cards})


DRAFT = 'kr_draft'


def _save_draft(request, draft):
    """Keep the draft in the database as well, so the teacher can leave it and come back; draft['saved_id'] ties the two."""
    row = KrDraft.objects.filter(pk=draft['saved_id'], owner=request.user).first() if draft.get('saved_id') else None
    row = row or KrDraft(owner=request.user)
    row.title = draft['title'][:160]
    row.data = {k: v for k, v in draft.items() if k != 'saved_id'}
    row.save()
    draft['saved_id'] = row.pk
    request.session[DRAFT] = draft
    return row


def _forget_draft(request):
    """The draft was sent or thrown away: drop the session copy and the saved one."""
    draft = request.session.pop(DRAFT, None) or {}
    if draft.get('saved_id'):
        KrDraft.objects.filter(pk=draft['saved_id'], owner=request.user).delete()


def _saved_drafts(request):
    rows = []
    for row in KrDraft.objects.filter(owner=request.user):
        variants = row.data.get('variants') or []
        rows.append({'pk': row.pk, 'title': row.title, 'variants': len(variants), 'tasks': sum(len(v) for v in variants),
                     'per_variant': len(variants[0]) if variants else 0, 'updated': row.updated_at})
    return rows


@staff_required
@require_POST
def kr_draft_open(request, pk):
    """Take a saved draft back into editing."""
    row = get_object_or_404(KrDraft, pk=pk, owner=request.user)
    request.session[DRAFT] = {**row.data, 'saved_id': row.pk}
    return redirect('teacher_kr_draft')


@staff_required
@require_POST
def kr_draft_copy(request, pk):
    """A saved draft once more under a new name, opened for editing: another КР from the same variants."""
    row = get_object_or_404(KrDraft, pk=pk, owner=request.user)
    title = f'{row.title} (копия)'[:160]
    copy = KrDraft.objects.create(owner=request.user, title=title, data={**deepcopy(row.data), 'title': title})
    request.session[DRAFT] = {**copy.data, 'saved_id': copy.pk}
    messages.success(request, f'Создана копия черновика «{row.title}». Правьте её — исходный черновик не изменится.')
    return redirect('teacher_kr_draft')


@staff_required
@require_POST
def copy_kr(request):
    """A КР that was already made becomes a new draft with the same variants, to change and send as another КР."""
    test_id = _int(request.POST.get('test'), 0, 0, 2_000_000_000)
    try:
        source = kr_client.variants_of(request.user, test_id)
    except kr_client.KrError as exc:
        messages.error(request, str(exc))
        return redirect('teacher_kr')
    subject = source.get('subject') if source.get('subject') in NUMBERS else 'inf'
    with using(subject):  # tasks that left the bank since (hidden, no answer) cannot be taken again
        valid = set(pool().filter(pk__in={i for ids in source['variants'] for i in ids}).values_list('pk', flat=True))
    variants = [[i for i in ids if i in valid] for ids in source['variants']]
    lost = sum(len(ids) for ids in source['variants']) - sum(len(ids) for ids in variants)
    if not any(variants):
        messages.error(request, 'Задачи этой КР больше нельзя взять из банка, копия не получилась.')
        return redirect('teacher_kr')
    title = f'{source["title"]} (копия)'[:160]
    _save_draft(request, {'subject': subject, 'title': title, 'group': source.get('group', ''), 'duration': _int(source.get('duration'), 45, 5, 300),
                          'level': '', 'source': '', 'year': '', 'variants': variants})
    messages.success(request, f'КР «{source["title"]}» скопирована в черновик: вариантов {len(variants)}.'
                              + (f' Задач, которых больше нет в банке, не перенесено: {lost}.' if lost else '') + ' Правьте и отправляйте как новую КР.')
    return redirect('teacher_kr_draft')


@staff_required
@require_POST
def kr_draft_delete(request, pk):
    row = get_object_or_404(KrDraft, pk=pk, owner=request.user)
    if (request.session.get(DRAFT) or {}).get('saved_id') == row.pk:
        request.session.pop(DRAFT, None)
    messages.success(request, f'Черновик «{row.title}» удалён.')
    row.delete()
    return redirect('teacher_kr')


def compose_draft(subject, plan, variants, level, source='', year='', exclude=(), fill=False):
    """Variants as lists of task ids, ordered by ЕГЭ number; the same sources as the КР API."""
    rng = random.SystemRandom()
    result = [[] for _ in range(variants)]
    with using(subject):
        for row in plan:
            if row['source'] == 'bank':
                chosen = from_bank(row['number'], row['count'], variants, row['ids'], rng, level or None, exclude=exclude,
                                   source=source, year=year, fill=fill)
            else:
                chosen = SOURCES[row['source']](row['number'], row['count'], variants, row['ids'], rng, level or None)
            for v in range(variants):
                result[v].extend(chosen[v * row['count']:(v + 1) * row['count']])
        numbers = dict(Task.all_objects.filter(pk__in={i for ids in result for i in ids}).values_list('pk', 'topic__number'))
    return [sorted(ids, key=lambda i: (numbers.get(i, 0), ids.index(i))) for ids in result]


def _other(draft, number, exclude_level=False):
    """One more random task of the number that is not in the draft yet."""
    used = {i for ids in draft['variants'] for i in ids}
    level = None if exclude_level else draft.get('level') or None
    source, year = draft.get('source', ''), draft.get('year', '')
    with using(draft['subject']):
        try:
            return from_bank(number, 1, 1, [], random.SystemRandom(), level, exclude=used, source=source, year=year)[0]
        except ComposeError:
            if level or source or year:
                return from_bank(number, 1, 1, [], random.SystemRandom(), None, exclude=used)[0]
            raise


def _usable_variants(user):
    """Variants of the catalogue a teacher can put into a КР: the visible ones that are published or the teacher's own."""
    return visible_variants(user).filter(Q(published=True) | Q(creator=user))


def _variant_task_ids(variant):
    """(ids in the variant's order that a КР can take, how many were left out: hidden or without an answer)."""
    ids = list(variant.items.order_by('position').values_list('task_id', flat=True))
    good = set(Task.all_objects.filter(pk__in=ids, published=True).exclude(answer='').values_list('pk', flat=True))
    taken = [i for i in ids if i in good]
    return taken, len(ids) - len(taken)


def _add_whole_variants(draft, variants):
    """Put each variant into the draft as a variant of the КР: into the first empty one, otherwise as a new one. Returns the notes."""
    notes = []
    for variant in variants:
        ids, left_out = _variant_task_ids(variant)
        if not ids:
            raise ComposeError(f'В варианте «{variant.title}» нет задач, которые можно взять в КР.')
        slot = next((k for k, have in enumerate(draft['variants']) if not have), None)
        if slot is None:
            if len(draft['variants']) >= MAX_VARIANTS:
                raise ComposeError(f'Вариантов может быть не больше {MAX_VARIANTS}.')
            draft['variants'].append(ids)
            slot = len(draft['variants']) - 1
        else:
            draft['variants'][slot] = ids
        notes.append(f'«{variant.title}» — вариант {slot + 1}' + (f' (без {left_out} задач без ответа или скрытых)' if left_out else ''))
    return notes


@staff_required
def kr_variants(request):
    """The teacher's variants of the catalogue for the draft's dialog «Добавить вариант целиком», with a search."""
    subject = request.GET.get('subject') if request.GET.get('subject') in NUMBERS else 'inf'
    query = request.GET.get('q', '').strip()[:100]
    with using(subject):
        found = _usable_variants(request.user).annotate(n=Count('items', distinct=True)).filter(n__gt=0)
        if query:
            found = found.filter(Q(title__icontains=query) | Q(collection__icontains=query))
        page = Paginator(found.order_by('-created_at', '-pk'), 20).get_page(request.GET.get('page'))
        cards = list(page.object_list)
    return render(request, 'teacher/kr_variants.html', {'cards': cards, 'page': page})


@staff_required
@require_POST
def variant_to_kr(request, pk):
    """«В КР целиком»: a variant of the catalogue goes into the КР draft as it is (a new draft, or one more variant of the open one)."""
    variant = get_object_or_404(_usable_variants(request.user), pk=pk)
    draft = request.session.get(DRAFT)
    if not draft or draft['subject'] != variant.subject:
        draft = {'subject': variant.subject, 'title': variant.title[:160], 'group': '', 'duration': min(variant.duration, 300), 'level': '',
                 'source': '', 'year': '', 'variants': []}
    try:
        notes = _add_whole_variants(draft, [variant])
    except ComposeError as exc:
        messages.error(request, str(exc))
        return redirect('variant', pk=pk)
    _save_draft(request, draft)
    messages.success(request, 'В черновик КР добавлен вариант: ' + '; '.join(notes) + '.')
    return redirect('teacher_kr_draft')


def _place(draft, v, task_id, at=None):
    ids = draft['variants'][v]
    if at is None:
        ids.append(task_id)
    else:
        ids[at] = task_id
    with using(draft['subject']):
        numbers = dict(Task.all_objects.filter(pk__in=ids).values_list('pk', 'topic__number'))
    draft['variants'][v] = sorted(ids, key=lambda i: (numbers.get(i, 0), ids.index(i)))


@staff_required
def teacher_kr_draft(request):
    """The assembled variants before they go to the test platform: remove, swap, pick or add tasks."""
    draft = request.session.get(DRAFT)
    if not draft:
        messages.info(request, 'Черновика КР нет — соберите его заново.')
        return redirect('teacher_kr')
    if request.method == 'POST':
        ajax = request.headers.get('X-Requested-With') == 'XMLHttpRequest'  # the catalogue picker adds tasks without leaving the page
        action = request.POST.get('action', '')
        v, at = _int(request.POST.get('v'), -1, -1, len(draft['variants']) - 1), _int(request.POST.get('i'), -1, -1, 99)
        number = _int(request.POST.get('number'), 0, 0, NUMBERS[draft['subject']])
        task_id = _int(request.POST.get('task'), 0, 0, 2_000_000_000)
        try:
            if action == 'remove' and v >= 0 and 0 <= at < len(draft['variants'][v]):
                draft['variants'][v].pop(at)
            elif action == 'swap' and v >= 0 and 0 <= at < len(draft['variants'][v]):
                with using(draft['subject']):
                    current = Task.all_objects.filter(pk=draft['variants'][v][at]).values_list('topic__number', flat=True).first()
                _place(draft, v, _other(draft, current), at)
            elif action == 'like_variant' and v >= 0 and draft['variants'][v]:
                # The teacher made one variant by hand: the others become variants like it, task by task.
                count = _int(request.POST.get('count'), 3, 1, MAX_VARIANTS - 1)
                with using(draft['subject']):
                    by_id = Task.all_objects.select_related('topic').in_bulk(draft['variants'][v])
                    tasks = [(by_id[i], by_id[i].topic.number) for i in draft['variants'][v] if i in by_id]
                    sets, missing, guessed = similar_to_tasks(tasks, count, draft.get('level'), draft.get('source'),
                                                              year=draft.get('year', ''))
                if not any(sets):
                    raise ComposeError('Похожих задач не нашлось — ослабьте уровень, источник или год черновика.')
                draft['variants'] = [draft['variants'][v]] + sets
                note = f' Для № {", ".join(map(str, missing))} похожих не хватило — добавьте их вручную.' if missing else ''
                note += f' Подобрано по номеру и формату без сравнения текста: {guessed}.' if guessed else ''
                first = 'К варианту 1' if v == 0 else f'Вариант {v + 1} стал первым, к нему'
                messages.success(request, f'{first} добавлено похожих вариантов: {len(sets)}.{note}')
                v = 0
            elif action == 'like' and v >= 0 and 0 <= at < len(draft['variants'][v]):
                # The closest task by meaning of the same number that is not in the draft yet.
                used = {i for ids in draft['variants'] for i in ids}
                with using(draft['subject']):
                    current = Task.all_objects.select_related('topic').get(pk=draft['variants'][v][at])
                    candidates = _filtered(pool(), draft.get('level'), draft.get('source'), draft.get('year')).exclude(pk__in=used)
                    numbers = [current.topic.number]
                    found = by_vector(current, candidates, numbers, 1) or by_structure(current, candidates, numbers)
                if not found:
                    raise ComposeError('Для этой задачи нет похожих по смыслу с уровнем и источником черновика — '
                                       'попробуйте «↻ Другая» или «🔍 Выбрать».')
                _place(draft, v, found[0], at)
            elif action in ('put', 'add') and v >= 0 and task_id:
                with using(draft['subject']):
                    if not pool().filter(pk=task_id).exists():
                        raise ComposeError('Эту задачу нельзя взять в КР: у неё нет ответа или она скрыта.')
                if task_id in draft['variants'][v]:
                    raise ComposeError('Эта задача уже есть в варианте.')
                _place(draft, v, task_id, at if action == 'put' and 0 <= at < len(draft['variants'][v]) else None)
            elif action == 'copy_variant' and v >= 0:
                # A variant once more right after itself: the quick way to a second variant is to copy and swap its tasks.
                if len(draft['variants']) >= MAX_VARIANTS:
                    raise ComposeError(f'Вариантов может быть не больше {MAX_VARIANTS}.')
                draft['variants'].insert(v + 1, list(draft['variants'][v]))
                messages.success(request, f'Вариант {v + 1} скопирован: это вариант {v + 2}. Замените в нём задачи.')
                v += 1
            elif action == 'add_variant':
                wanted = [int(p) for p in request.POST.getlist('variant') if p.isdigit()][:MAX_VARIANTS]
                with using(draft['subject']):
                    found = {x.pk: x for x in _usable_variants(request.user).filter(pk__in=wanted)}
                    chosen = [found[p] for p in wanted if p in found]
                    if not chosen:
                        raise ComposeError('Такого варианта нет в вашем каталоге.')
                    notes = _add_whole_variants(draft, chosen)
                    v = max(len(draft['variants']) - 1, 0)
                messages.success(request, 'Добавлено: ' + '; '.join(notes) + '.')
            elif action == 'add_random' and v >= 0 and number:
                _place(draft, v, _other(draft, number))
            elif action == 'add_number' and number:
                for k in range(len(draft['variants'])):
                    _place(draft, k, _other(draft, number))
            elif action == 'remove_number' and number:
                with using(draft['subject']):
                    drop = set(Task.all_objects.filter(topic__number=number, pk__in={i for ids in draft['variants'] for i in ids})
                               .values_list('pk', flat=True))
                draft['variants'] = [[i for i in ids if i not in drop] for ids in draft['variants']]
            elif action == 'meta':
                draft['title'] = request.POST.get('title', '').strip()[:160] or draft['title']
                draft['group'] = request.POST.get('group', '').strip()[:120]
                draft['duration'] = _int(request.POST.get('duration'), draft['duration'], 5, 300)
                messages.success(request, 'Название, группа и время сохранены.')
            elif action == 'discard':
                _forget_draft(request)
                return redirect('teacher_kr')
            elif action == 'send':
                if 'duration' in request.POST:
                    draft['title'] = request.POST.get('title', '').strip()[:160] or draft['title']
                    draft['group'] = request.POST.get('group', '').strip()[:120]
                    draft['duration'] = _int(request.POST.get('duration'), draft['duration'], 5, 300)
                if not all(draft['variants']):
                    raise ComposeError('В каждом варианте должна быть хотя бы одна задача.')
                if draft.get('edit_test'):  # an already created КР is changed in place: its codes stay
                    changed = draft['variants'] != draft.get('edit_original')  # the tasks go to the platform only when they were changed here
                    done = kr_client.update(request.user, draft['edit_test'], title=draft['title'], group=draft['group'], duration=draft['duration'],
                                            exact=draft['variants'] if changed else None)
                    _forget_draft(request)
                    messages.success(request, f'КР «{done["test"]["title"]}» изменена: коды для учеников остались прежними.')
                    return redirect('teacher_kr')
                made = kr_client.create(request.user, draft['title'], draft['group'], draft['subject'], [], len(draft['variants']),
                                        draft['duration'], exact=draft['variants'])
                _forget_draft(request)
                messages.success(request, f'КР «{made["test"]["title"]}» отправлена и открыта. Код для учеников: {made["code"]}.')
                return redirect(f'{reverse("teacher_kr")}?subject={draft["subject"]}&new={made["code"]}')
        except (ComposeError, kr_client.KrError) as exc:
            if ajax:  # the picker stays open and shows the reason itself
                return JsonResponse({'ok': False, 'error': str(exc)})
            messages.error(request, str(exc))
        _save_draft(request, draft)
        if ajax:
            return JsonResponse({'ok': True, 'variant': v + 1, 'count': len(draft['variants'][v]) if v >= 0 else 0})
        return redirect(f'{reverse("teacher_kr_draft")}#v{max(v, 0) + 1}')
    with using(draft['subject']):
        tasks = {t.pk: t for t in Task.all_objects.filter(pk__in={i for ids in draft['variants'] for i in ids})
                 .select_related('topic').prefetch_related('content_blocks')}
    variants = [{'number': k + 1, 'index': k, 'tasks': [tasks[i] for i in ids if i in tasks]} for k, ids in enumerate(draft['variants'])]
    numbers = sorted({t.topic.number for t in tasks.values()})
    return render(request, 'teacher/kr_draft.html', {
        'draft': draft, 'variants': variants, 'max_variants': MAX_VARIANTS, 'numbers': numbers, 'all_numbers': range(1, NUMBERS[draft['subject']] + 1),
        'level_title': levels_title(draft.get('level')), 'year_title': year_title(draft.get('year', '')), 'nav': 'teacher', 'workspace_section': 'works',
        'levels': LEVELS.items(), 'source_choices': SOURCE_CHOICES.items(), 'year_choices': year_choices_of(draft['subject']),
        'tuple_choices': seventeen.CHOICES,
        'bank_sorts': _bank_sorts(),
        'meaning_on': semantic_search.available(), 'photo_on': ocr.available(),
        'current_route': 'teacher_kr', 'picker_url': f'{reverse("teacher_kr_tasks")}?subject={draft["subject"]}',
        'variants_url': f'{reverse("teacher_kr_variants")}?subject={draft["subject"]}'})


@staff_required
@require_POST
def edit_kr(request):
    """A КР that was already made opens in the draft editor; saving there changes this КР (its codes stay), no new one is made."""
    test_id = _int(request.POST.get('test'), 0, 0, 2_000_000_000)
    try:
        source = kr_client.variants_of(request.user, test_id)
    except kr_client.KrError as exc:
        messages.error(request, str(exc))
        return redirect('teacher_kr')
    subject = source.get('subject') if source.get('subject') in NUMBERS else 'inf'
    with using(subject):  # tasks that left the bank since cannot be shown again
        valid = set(pool().filter(pk__in={i for ids in source['variants'] for i in ids}).values_list('pk', flat=True))
    variants = [[i for i in ids if i in valid] for ids in source['variants']]
    if not any(variants):
        messages.error(request, 'Задачи этой КР больше нельзя взять из банка, открыть её для изменения не получилось.')
        return redirect('teacher_kr')
    _save_draft(request, {'subject': subject, 'title': source['title'], 'group': source.get('group', ''), 'duration': _int(source.get('duration'), 45, 5, 300),
                          'level': '', 'source': '', 'year': '', 'variants': variants, 'edit_test': test_id, 'edit_original': deepcopy(variants)})
    messages.info(request, f'КР «{source["title"]}» открыта для изменения. Правьте название, группу, время и задачи и нажмите «Сохранить изменения в КР».')
    return redirect('teacher_kr_draft')


@staff_required
@require_POST
def delete_kr(request):
    """A КР is removed for good with its codes, pupils' answers and files; the test platform keeps a copy of the data for a rescue."""
    test_id = _int(request.POST.get('test'), 0, 0, 2_000_000_000)
    try:
        title = next((t['title'] for t in kr_client.tests_of(request.user) if t['id'] == test_id), '')
        kr_client.delete(request.user, test_id)
    except kr_client.KrError as exc:
        messages.error(request, str(exc))
        return redirect('teacher_kr')
    messages.success(request, f'КР «{title}» удалена вместе с кодами и результатами.' if title else 'КР удалена вместе с кодами и результатами.')
    return redirect('teacher_kr')


@staff_required
@require_POST
def again_kr(request):
    """The same КР once more with a new code (another group, another day)."""
    test_id = _int(request.POST.get('test'), 0, 0, 2_000_000_000)
    try:
        made = kr_client.open_again(request.user, test_id)
    except kr_client.KrError as exc:
        messages.error(request, str(exc))
        return redirect('teacher_kr')
    messages.success(request, f'КР «{made["test"]["title"]}» открыта ещё раз. Новый код для учеников: {made["code"]}.')
    return redirect(f'{reverse("teacher_kr")}?new={made["code"]}')


@staff_required
@require_POST
def classify_task(request, pk):
    """The teacher moves a task to another level or exam source at once; the automatic sorting leaves it alone after."""
    from django.http import JsonResponse
    task = Task.all_objects.filter(pk=pk).first()
    if not task:
        return JsonResponse({'error': 'Нет такой задачи.'}, status=404)
    sources = dict(Task._meta.get_field('exam_source').choices)
    fields = ['exam_source_manual', 'exam_source', 'difficulty', 'original_difficulty']
    if 'exam_source' in request.POST:
        code = request.POST['exam_source']
        if code and code not in sources:
            return JsonResponse({'error': 'Неизвестный источник.'}, status=400)
        if 'difficulty' in request.POST:
            task.exam_source = code
        else:
            apply_source(task, code)  # an official source brings the «ЕГЭ» level, another one gives the own level back
    if 'difficulty' in request.POST:
        if request.POST['difficulty'] not in LEVELS:
            return JsonResponse({'error': 'Неизвестный уровень.'}, status=400)
        task.difficulty = request.POST['difficulty']
    task.exam_source_manual = True
    task.save(update_fields=fields)
    return JsonResponse({'difficulty': task.difficulty, 'difficulty_label': task.get_difficulty_display(),
                         'exam_source': task.exam_source, 'exam_source_label': task.get_exam_source_display()})


MAX_SIMILAR = 10


def _bank_sorts():
    return [(value, label) for value, (_, _, label) in BANK_SORTS.items()]


def _year(value):
    """A year filter value: «2025», «2025+» or ''."""
    value = (value or '').strip()
    return value if value.rstrip('+').isdigit() and len(value.rstrip('+')) == 4 else ''


def year_choices_of(subject):
    with using(subject):
        return year_choices()


def _filtered(tasks, level='', source='', year=''):
    """Bank tasks of the asked levels (one or several), exam source and year when they are asked for."""
    if levels_of(level):
        tasks = tasks.filter(difficulty__in=levels_of(level))
    if source in SOURCE_CHOICES:
        tasks = by_source(tasks, source)
    return by_year(tasks, _year(year))


def similar_sets(variant, count, level='', source='', group=None, year=''):
    """Return similar sets, missing numbers and a count of matches found by format."""
    items = list(variant.items.select_related('task__topic').order_by('position'))
    with using(variant.subject):
        return similar_to_tasks([(item.task, item.number) for item in items], count, level, source, group, year)


def similar_to_tasks(tasks, count, level='', source='', group=None, year='', used=()):
    """(sets of task ids, numbers left without a task, matches found by format): each (task, number) swapped for the
    closest one by meaning of the same number, of the asked level, source and year, not solved yet by the group's
    pupils; no task is repeated (nor taken from `used`), and 20–21 follow the 19 chosen in the same set."""
    from .models import Practice
    used = {task.pk for task, _ in tasks} | set(used)
    if group:
        used |= set(Practice.objects.filter(user__in=group.students.all(), correct=True).values_list('task_id', flat=True))
    sets, missing, guessed = [], set(), 0
    bank = _filtered(pool(), level, source, year)
    # Source IDs only link game tasks in informatics. Match the template's exact group, including repeated 19–21 blocks.
    game_bank = Task.objects.filter(published=True, in_catalog=True).exclude(answer='')
    keys = {(task.source_system, task.external_id) for task, number in tasks
            if number == 19 and task.source_system and task.external_id} if current_subject() == 'inf' else set()
    linked = {key: {number for task, number in tasks if (task.source_system, task.external_id) == key and number in (20, 21)}
              for key in keys}
    for _ in range(count):
        ids, groups = [], {}
        for task, number in tasks:
            found = []
            key = task.source_system, task.external_id
            if number in linked.get(key, ()):
                if key in groups:
                    first = groups[key]
                    found = list(game_bank.filter(topic__number=number, source_system=first.source_system,
                                                  external_id=first.external_id).exclude(pk__in=used).values_list('pk', flat=True)[:1])
            else:
                candidates = bank.exclude(pk__in=used)
                if number == 19 and linked.get(key):
                    for follow_up in sorted(linked[key]):
                        available_partner = game_bank.filter(topic__number=follow_up, source_system=OuterRef('source_system'),
                                                             external_id=OuterRef('external_id')).exclude(pk__in=used).exclude(source_system='')
                        candidates = candidates.filter(Exists(available_partner))
                found = by_vector(task, candidates, [number], 1)
                if not found:
                    found = by_structure(task, candidates, [number])
                    guessed += bool(found)
            if not found:
                missing.add(number)
                continue
            used.add(found[0])
            ids.append(found[0])
            if number == 19 and linked.get(key):
                groups[key] = Task.all_objects.get(pk=found[0])
        sets.append(ids)
    return sets, sorted(missing), guessed


@staff_required
@require_POST
def similar_variant(request, pk):
    """Variants like the chosen one: into the КР draft, or as variants for practice on the platform."""
    from django.shortcuts import get_object_or_404
    from .services import create_variant
    from .views import visible_variants
    variant = get_object_or_404(visible_variants(request.user), pk=pk)
    from .assignments import own_groups
    count = _int(request.POST.get('count'), 1, 1, MAX_SIMILAR)
    level, source, year = level_value(request.POST.getlist('level')), request.POST.get('source', ''), _year(request.POST.get('year'))
    group = own_groups(request.user).filter(pk=request.POST.get('group')).first() if request.POST.get('group', '').isdigit() else None
    sets, missing, guessed = similar_sets(variant, count, level, source, group, year)
    if not all(sets):
        messages.error(request, 'Не нашлось похожих задач с этими условиями — ослабьте уровень, источник или год.')
        return redirect(f'{reverse("variant", args=[pk])}#similar')
    lacking = f' Для № {", ".join(map(str, missing))} похожих задач с этими условиями не хватило — добавьте их в черновике.' if missing else ''
    if guessed:
        lacking += f' Подобрано по номеру и формату без сравнения текста: {guessed}.'
    title = f'Похожий на «{variant.title}»'[:160]
    if request.POST.get('to') == 'kr':
        _save_draft(request, {'subject': variant.subject, 'title': title, 'group': group.title if group else '',
                              'duration': min(variant.duration, 300), 'level': level,
                              'source': source if source in SOURCE_CHOICES else '', 'year': year, 'variants': sets})
        messages.success(request, f'Черновик КР: {count} вар., в каждом задачи, похожие на «{variant.title}».{lacking}')
        return redirect('teacher_kr_draft')
    publish = request.POST.get('publish') == '1'
    with using(variant.subject):
        made = [create_variant(creator=request.user, title=f'{title} · {k}' if count > 1 else title, topics=[], kind=variant.kind,
                               task_ids=' '.join(map(str, ids)), duration=variant.duration, group=group or variant.group, published=publish)
                for k, ids in enumerate(sets, 1)]
    for new in made:
        new.scoring, new.hide_answers = variant.scoring, variant.hide_answers
        new.save(update_fields=['scoring', 'hide_answers'])
    shown = 'открыты ученикам' if publish else 'пока скрыты от учеников (опубликовать — в кабинете преподавателя)'
    messages.success(request, f'Создано похожих вариантов: {len(made)}, они {shown}.{lacking}')
    return redirect('variant', pk=made[0].pk)
