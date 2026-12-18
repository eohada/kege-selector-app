"""Summaries derived only from published platform results."""
from datetime import timedelta

from sqlalchemy import func

from app.models import Assignment, Student, Submission, UserAchievement, db
from app.utils.timezone import utc_now


def progress_summary(student_ids, *, include_achievements=False):
    base = db.session.query(Submission).filter(Submission.student_id.in_(student_ids),
        Submission.results_published_at.isnot(None), Submission.percentage.isnot(None))
    end = utc_now()
    weeks = []
    for offset in range(3, -1, -1):
        right, left = end - timedelta(days=7 * offset), end - timedelta(days=7 * (offset + 1))
        average, count = base.filter(Submission.results_published_at >= left,
            Submission.results_published_at < right).with_entities(func.avg(Submission.percentage),
                func.count(Submission.submission_id)).first()
        weeks.append({'ends_at': right.isoformat().replace('+00:00', 'Z'), 'count': count,
                      'average': round(float(average), 1) if average is not None else None})
    low = (base.join(Assignment, Assignment.assignment_id == Submission.assignment_id)
           .filter(Submission.percentage < 60).order_by(Submission.results_published_at.desc())
           .with_entities(Assignment.title, Submission.percentage, Submission.assignment_id,
                          Submission.submission_id, Submission.student_id).limit(5).all())
    result = {'weeks': weeks, 'review': [{'title': title, 'percentage': percentage,
              'assignment_id': aid, 'submission_id': sid, 'student_id': student}
              for title, percentage, aid, sid, student in low]}
    if include_achievements:
        from app.utils.achievement_service import ACHIEVEMENTS_REGISTRY, LEGACY_KEY_MAP
        students = Student.query.filter(Student.student_id.in_(student_ids)).all()
        result['experience'] = [{'student_id': s.student_id, 'xp': s.xp, 'level': s.level} for s in students]
        achievements = (UserAchievement.query.filter(UserAchievement.student_id.in_(student_ids))
                        .order_by(UserAchievement.unlocked_at.desc()).limit(20).all())
        result['achievements'] = [ACHIEVEMENTS_REGISTRY.get(LEGACY_KEY_MAP.get(a.achievement_key, a.achievement_key), {})
                                  .get('title', 'Достижение') for a in achievements]
    return result
