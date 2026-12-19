"""Scoped summaries of published results and recorded learning evidence."""
from datetime import timedelta

from sqlalchemy import func

from app.models import (Assignment, ExamSkill, Lesson, LessonOutcome, Student, StudentSkill,
                        Submission, UserAchievement, db)
from app.utils.timezone import utc_now


def learning_topics(student_ids, *, include_covered=True):
    """Use recorded skills and completed lesson outcomes, omitting private notes."""
    from app.telegram import sandbox_scope

    ids = list(student_ids)
    if not ids:
        return {'mastered': [], 'weak': [], 'recommendations': [], 'covered': []}
    names = dict(db.session.query(Student.student_id, Student.name).filter(Student.student_id.in_(ids)).all())
    skills = (db.session.query(StudentSkill, ExamSkill)
              .join(ExamSkill, ExamSkill.skill_id == StudentSkill.skill_id)
              .filter(StudentSkill.student_id.in_(ids), StudentSkill.last_checked_at.isnot(None)))
    now = utc_now()
    from app.utils.timezone import to_utc_instant
    def entry(pair):
        row, skill = pair
        return {'student_id': row.student_id, 'student_name': names.get(row.student_id), 'skill_id': skill.skill_id,
                'title': skill.title, 'topic': skill.topic, 'percent': row.mastery_percent}

    mastered = [entry(p) for p in skills.filter(StudentSkill.state == 'mastered')
                .order_by(StudentSkill.last_checked_at.desc(), ExamSkill.skill_id).limit(20).all()]
    weak = [entry(p) for p in skills.filter(StudentSkill.mastery_percent < 60)
            .order_by(StudentSkill.mastery_percent, ExamSkill.skill_id).limit(20).all()]
    due = (skills.filter(StudentSkill.next_review_at.isnot(None), StudentSkill.next_review_at <= now)
           .order_by(StudentSkill.next_review_at, ExamSkill.skill_id).limit(20).all())
    recommendations, selected = [], set()
    for pair in due:
        row, skill = pair
        if to_utc_instant(row.next_review_at, assume_utc_if_naive=True) <= now:
            recommendations.append({**entry(pair), 'reason': 'scheduled'})
            selected.add((row.student_id, skill.skill_id))
    for item in weak:
        key = (item['student_id'], item['skill_id'])
        if key not in selected:
            recommendations.append({**item, 'reason': 'weak'})
    covered, seen = [], set()
    lessons = []
    if include_covered:
        lessons = (sandbox_scope.scoped(db.session.query(Lesson, LessonOutcome), Lesson)
                   .join(LessonOutcome, LessonOutcome.lesson_id == Lesson.lesson_id)
                   .filter(Lesson.student_id.in_(ids), Lesson.status == 'completed')
                   .order_by(Lesson.lesson_date.desc(), Lesson.lesson_id.desc()).limit(100).all())
    for lesson, outcome in lessons:
        for title in outcome.covered if isinstance(outcome.covered, list) else ():
            if not isinstance(title, str) or not title.strip():
                continue
            key = (lesson.student_id, title.strip())
            if key not in seen:
                seen.add(key)
                covered.append({'student_id': lesson.student_id, 'student_name': names.get(lesson.student_id),
                                'title': key[1][:200]})
    return {'mastered': mastered, 'weak': weak, 'recommendations': recommendations[:20],
            'covered': covered[:20]}


def progress_summary(student_ids, *, include_achievements=False, teacher_id=None):
    from app.telegram import sandbox_scope

    student_ids = list(student_ids)
    base = sandbox_scope.scoped(db.session.query(Submission).join(
        Assignment, Assignment.assignment_id == Submission.assignment_id), Assignment).filter(Submission.student_id.in_(student_ids),
        Submission.results_published_at.isnot(None), Submission.percentage.isnot(None))
    if teacher_id is not None:
        from sqlalchemy import or_
        base = base.filter(or_(Assignment.created_by_id == teacher_id,
            db.session.query(Lesson.lesson_id).filter(Lesson.lesson_id == Assignment.lesson_id,
                                                     Lesson.teacher_id == teacher_id).exists()))
    end = utc_now()
    weeks = []
    for offset in range(3, -1, -1):
        right, left = end - timedelta(days=7 * offset), end - timedelta(days=7 * (offset + 1))
        average, count = base.filter(Submission.results_published_at >= left,
            Submission.results_published_at < right).with_entities(func.avg(Submission.percentage),
                func.count(Submission.submission_id)).first()
        weeks.append({'ends_at': right.isoformat().replace('+00:00', 'Z'), 'count': count,
                      'average': round(float(average), 1) if average is not None else None})
    low = (base.filter(Submission.percentage < 60).order_by(Submission.results_published_at.desc())
           .with_entities(Assignment.title, Submission.percentage, Submission.assignment_id,
                          Submission.submission_id, Submission.student_id).limit(5).all())
    result = {'weeks': weeks, 'review': [{'title': title, 'percentage': percentage,
              'assignment_id': aid, 'submission_id': sid, 'student_id': student}
              for title, percentage, aid, sid, student in low]}
    if teacher_id is None:
        result['topics'] = learning_topics(student_ids)
    if include_achievements:
        from app.utils.achievement_service import ACHIEVEMENTS_REGISTRY, LEGACY_KEY_MAP
        students = Student.query.filter(Student.student_id.in_(student_ids)).all()
        result['experience'] = [{'student_id': s.student_id, 'xp': s.xp, 'level': s.level} for s in students]
        achievements = (UserAchievement.query.filter(UserAchievement.student_id.in_(student_ids))
                        .order_by(UserAchievement.unlocked_at.desc()).limit(20).all())
        result['achievements'] = [ACHIEVEMENTS_REGISTRY.get(LEGACY_KEY_MAP.get(a.achievement_key, a.achievement_key), {})
                                  .get('title', 'Достижение') for a in achievements]
    return result
