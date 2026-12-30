"""Internal API endpoints for ORISTERA Command Center Release Notes Inbox.

Protected by the exact same TELEGRAM_MONITOR_TOKEN auth as
/internal/observability/telegram/summary (hmac.compare_digest).
"""
from __future__ import annotations

from flask import Blueprint, jsonify, request

from app.models import db
from app.telegram.observability import _authorized
from app.telegram.release_updates import (
    ReleaseUpdateProposal,
    dispatch_proposal,
    parse_tomsk_schedule_input,
    reopen_proposal,
    retry_failed_deliveries,
    send_test_to_creator,
    serialize_proposal_detail,
    serialize_proposal_summary,
)

release_updates_internal_bp = Blueprint('release_updates_internal', __name__)


def _require_auth():
    if not _authorized():
        return jsonify({'ok': False, 'error': 'forbidden'}), 403
    return None


@release_updates_internal_bp.route('/internal/release-updates', methods=['GET'])
def list_release_updates():
    denied = _require_auth()
    if denied:
        return denied
    status_filter = (request.args.get('status') or '').strip().lower()
    q = ReleaseUpdateProposal.query.order_by(ReleaseUpdateProposal.id.desc())
    if status_filter in {'draft', 'scheduled', 'sending', 'sent', 'cancelled'}:
        q = q.filter(ReleaseUpdateProposal.status == status_filter)
    items = q.limit(100).all()
    active_count = ReleaseUpdateProposal.query.filter(
        ReleaseUpdateProposal.status.in_(['draft', 'scheduled'])
    ).count()
    return jsonify({
        'ok': True,
        'active_count': int(active_count),
        'items': [serialize_proposal_summary(p) for p in items],
    })


@release_updates_internal_bp.route('/internal/release-updates/<int:proposal_id>', methods=['GET'])
def get_release_update(proposal_id: int):
    denied = _require_auth()
    if denied:
        return denied
    proposal = db.session.get(ReleaseUpdateProposal, proposal_id)
    if not proposal:
        return jsonify({'ok': False, 'error': 'not_found'}), 404
    return jsonify({'ok': True, **serialize_proposal_detail(proposal)})


@release_updates_internal_bp.route('/internal/release-updates/<int:proposal_id>', methods=['PATCH'])
def update_release_update(proposal_id: int):
    denied = _require_auth()
    if denied:
        return denied
    proposal = db.session.get(ReleaseUpdateProposal, proposal_id)
    if not proposal:
        return jsonify({'ok': False, 'error': 'not_found'}), 404
    if proposal.status in {'sent', 'sending', 'cancelled'}:
        return jsonify({'ok': False, 'error': f'cannot_edit_{proposal.status}'}), 409

    data = request.get_json(silent=True) or {}
    if 'title' in data:
        proposal.title = str(data['title'] or '').strip()[:200]
    if 'text_students' in data:
        proposal.text_students = str(data['text_students'] or '').strip()
    if 'text_teachers' in data:
        proposal.text_teachers = str(data['text_teachers'] or '').strip()
    if 'text_parents' in data:
        proposal.text_parents = str(data['text_parents'] or '').strip()
    if 'text_admins' in data:
        proposal.text_admins = str(data['text_admins'] or '').strip()
    if 'version' in data and str(data['version']).strip():
        proposal.version = str(data['version']).strip()[:32]
    if 'audience' in data and data['audience'] in {'students', 'teachers', 'tutors', 'parents', 'admins', 'both', 'selected'}:
        proposal.audience = data['audience']
    if 'variant' in data and data['variant'] in {'auto', 'students', 'teachers', 'tutors', 'parents', 'admins'}:
        proposal.variant = data['variant']
    if 'silent' in data:
        proposal.silent = bool(data['silent'])
    db.session.commit()
    return jsonify({'ok': True, 'proposal': serialize_proposal_summary(proposal)})


@release_updates_internal_bp.route('/internal/release-updates/<int:proposal_id>/send', methods=['POST'])
def send_release_update(proposal_id: int):
    denied = _require_auth()
    if denied:
        return denied
    data = request.get_json(silent=True) or {}
    audiences = data.get('audiences')
    if audiences is not None:
        if not isinstance(audiences, list):
            return jsonify({'ok': False, 'error': 'invalid_audiences'}), 400
        res = dispatch_proposal(
            proposal_id,
            audiences=audiences,
            silent=data.get('silent'),
            send_creator_copy=bool(data.get('send_creator_copy', False)),
        )
        status = int(res.pop('status_code', 200 if res.get('ok') else 409))
        return jsonify(res), status
    audience = data.get('audience')
    if audience not in {None, 'students', 'teachers', 'both', 'selected'}:
        return jsonify({'ok': False, 'error': 'invalid_audience'}), 400
    variant = data.get('variant')
    if variant not in {None, 'auto', 'students', 'teachers'}:
        return jsonify({'ok': False, 'error': 'invalid_variant'}), 400
    res = dispatch_proposal(
        proposal_id,
        audience=audience,
        silent=data.get('silent'),
        target_user_ids=data.get('target_user_ids'),
        variant=variant,
    )
    status = 200 if res.get('ok') else 409
    return jsonify(res), status


@release_updates_internal_bp.route('/internal/release-updates/<int:proposal_id>/schedule', methods=['POST'])
def schedule_release_update(proposal_id: int):
    denied = _require_auth()
    if denied:
        return denied
    proposal = db.session.get(ReleaseUpdateProposal, proposal_id)
    if not proposal:
        return jsonify({'ok': False, 'error': 'not_found'}), 404
    if proposal.status in {'sent', 'sending', 'cancelled'}:
        return jsonify({'ok': False, 'error': f'already_{proposal.status}'}), 409

    data = request.get_json(silent=True) or {}
    raw_time = str(data.get('scheduled_for_tomsk') or '').strip()
    try:
        scheduled_utc = parse_tomsk_schedule_input(raw_time)
    except ValueError as exc:
        return jsonify({'ok': False, 'error': str(exc)}), 400

    audience = data.get('audience')
    if audience in {'students', 'teachers', 'both', 'selected'}:
        proposal.audience = audience
        proposal.send_mode = 'selected' if audience == 'selected' else 'all'
    variant = data.get('variant')
    if variant in {'auto', 'students', 'teachers'}:
        proposal.variant = variant
    if 'silent' in data:
        proposal.silent = bool(data['silent'])
    if isinstance(data.get('target_user_ids'), list):
        proposal.target_user_ids = [int(x) for x in data['target_user_ids'] if str(x).isdigit()]
    proposal.status = 'scheduled'
    proposal.scheduled_for = scheduled_utc
    db.session.commit()
    return jsonify({'ok': True, 'proposal': serialize_proposal_summary(proposal)})


@release_updates_internal_bp.route('/internal/release-updates/<int:proposal_id>/cancel', methods=['POST'])
def cancel_release_update(proposal_id: int):
    denied = _require_auth()
    if denied:
        return denied
    proposal = db.session.get(ReleaseUpdateProposal, proposal_id)
    if not proposal:
        return jsonify({'ok': False, 'error': 'not_found'}), 404
    if proposal.status in {'sent', 'sending'}:
        return jsonify({'ok': False, 'error': f'already_{proposal.status}'}), 409
    proposal.status = 'cancelled'
    proposal.scheduled_for = None
    db.session.commit()
    return jsonify({'ok': True, 'proposal': serialize_proposal_summary(proposal)})


@release_updates_internal_bp.route('/internal/release-updates/<int:proposal_id>/reopen', methods=['POST'])
def reopen_release_update(proposal_id: int):
    denied = _require_auth()
    if denied:
        return denied
    res = reopen_proposal(proposal_id)
    code = int(res.pop('status_code', 200 if res.get('ok') else 409))
    return jsonify(res), code


@release_updates_internal_bp.route('/internal/release-updates/<int:proposal_id>/retry-failed', methods=['POST'])
def retry_release_update_failed(proposal_id: int):
    denied = _require_auth()
    if denied:
        return denied
    res = retry_failed_deliveries(proposal_id)
    return jsonify(res), (200 if res.get('ok') else 404)


@release_updates_internal_bp.route('/internal/release-updates/<int:proposal_id>/test-self', methods=['POST'])
def test_self_release_update(proposal_id: int):
    denied = _require_auth()
    if denied:
        return denied
    data = request.get_json(silent=True) or {}
    variant = data.get('variant') or 'both'
    if variant not in {'students', 'teachers', 'both'}:
        return jsonify({'ok': False, 'error': 'invalid_variant'}), 400
    res = send_test_to_creator(
        proposal_id,
        variant=variant,
        silent=bool(data.get('silent', False)),
    )
    if res.get('error') == 'not_found':
        return jsonify(res), 404
    return jsonify(res), (200 if res.get('ok') else 502)
