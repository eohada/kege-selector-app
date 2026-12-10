/**
 * BooStudy Unified Timezone Contract (static/js/timezone-contract.js)
 * 
 * Rules:
 * 1. The viewer's profile IANA timezone (from <meta name="user-timezone-effective">)
 *    is the single source of truth for display.
 * 2. All server events and deadlines are delivered as UTC instants (ISO with 'Z').
 * 3. Form input: local date + local time + profile IANA timezone -> converted to UTC ISO once.
 * 4. Display: formatted in viewer's timezone using Intl.DateTimeFormat with explicit timeZone.
 */
(function(window) {
  'use strict';

  function getViewerTz() {
    const meta = document.querySelector('meta[name="user-timezone-effective"]');
    const val = meta ? meta.getAttribute('content') : null;
    return (val && val.trim()) ? val.trim() : 'Europe/Moscow';
  }

  function setViewerTz(tzName) {
    if (!tzName) return;
    const meta = document.querySelector('meta[name="user-timezone-effective"]');
    if (meta) {
      meta.setAttribute('content', tzName.trim());
    }
    // Dispatch event so all listening widgets update in real time
    window.dispatchEvent(new CustomEvent('boostudy:timezone-changed', {
      detail: { timezone: tzName.trim() }
    }));
  }

  function pad2(n) {
    return String(n).padStart(2, '0');
  }

  function parseInstant(value) {
    if (value instanceof Date) return isNaN(value.getTime()) ? null : value;
    const raw = String(value || '').trim();
    if (!/(?:Z|[+-]\d{2}:?\d{2})$/i.test(raw)) return null;
    const date = new Date(raw);
    return isNaN(date.getTime()) ? null : date;
  }

  function partsAt(instant, timeZone) {
    const parts = Object.fromEntries(new Intl.DateTimeFormat('en-CA', {
      timeZone, year: 'numeric', month: '2-digit', day: '2-digit',
      hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23'
    }).formatToParts(instant).map(p => [p.type, p.value]));
    return {year: +parts.year, month: +parts.month, day: +parts.day,
      hour: +parts.hour, minute: +parts.minute, second: +parts.second};
  }

  function localPartsEpoch(instant, timeZone) {
    const p = partsAt(instant, timeZone);
    return Date.UTC(p.year, p.month - 1, p.day, p.hour, p.minute, p.second);
  }

  function offsetMinutesAt(instant, timeZone) {
    const wholeSecond = Math.floor(instant.getTime() / 1000) * 1000;
    return Math.round((localPartsEpoch(new Date(wholeSecond), timeZone) - wholeSecond) / 60000);
  }

  function formatSignedOffset(minutes) {
    const sign = minutes < 0 ? '-' : '+';
    const abs = Math.abs(minutes);
    const rem = abs % 60;
    return `${sign}${Math.floor(abs / 60)}${rem ? `:${pad2(rem)}` : ''}`;
  }

  function formatMoscowOffset(instant, timeZone) {
    const date = parseInstant(instant);
    if (!date) return '';
    const zone = timeZone || getViewerTz();
    return formatSignedOffset(offsetMinutesAt(date, zone) - offsetMinutesAt(date, 'Europe/Moscow'));
  }

  function timezoneExplanation(timeZone, instant) {
    const zone = timeZone || getViewerTz();
    const date = parseInstant(instant) || new Date();
    const names = {'Europe/Kaliningrad':'Калининградское время','Europe/Moscow':'Московское время',
      'Europe/Samara':'Самарское время','Asia/Yekaterinburg':'Екатеринбургское время',
      'Asia/Omsk':'Омское время','Asia/Tomsk':'Томское время','Asia/Krasnoyarsk':'Красноярское время',
      'Asia/Irkutsk':'Иркутское время','Asia/Yakutsk':'Якутское время',
      'Asia/Vladivostok':'Владивостокское время','Asia/Magadan':'Магаданское время',
      'Asia/Kamchatka':'Камчатское время'};
    return `${names[zone] || zone} · МСК${formatMoscowOffset(date, zone)} · UTC${formatSignedOffset(offsetMinutesAt(date, zone))}`;
  }

  /**
   * Convert local date ("YYYY-MM-DD" or "DD.MM.YYYY") and time ("HH:MM")
   * in specified IANA timezone into strict UTC ISO-8601 string (with 'Z').
   */
  function localToUtcIso(dateStr, timeStr, timeZone, fold, ambiguousPolicy) {
    if (!dateStr) return null;
    const tz = (timeZone && timeZone.trim()) ? timeZone.trim() : getViewerTz();
    
    let year = 2026, month = 1, day = 1;
    const cleanDate = dateStr.trim();
    if (cleanDate.includes('.')) {
      const parts = cleanDate.split('.').map(Number);
      day = parts[0];
      month = parts[1];
      year = parts[2];
    } else {
      const parts = cleanDate.split('-').map(Number);
      year = parts[0];
      month = parts[1];
      day = parts[2];
    }

    let hour = 12, minute = 0;
    if (timeStr) {
      const tParts = timeStr.trim().split(':').map(Number);
      hour = isNaN(tParts[0]) ? 12 : tParts[0];
      minute = isNaN(tParts[1]) ? 0 : tParts[1];
    }

    const desiredLocalMs = Date.UTC(year, month - 1, day, hour, minute, 0);
    const target = {year, month, day, hour, minute, second: 0};
    const offsets = new Set();
    for (let delta = -72; delta <= 72; delta += 3) {
      offsets.add(offsetMinutesAt(new Date(desiredLocalMs + delta * 3600000), tz));
    }
    const candidates = [...offsets]
      .map(offset => new Date(desiredLocalMs - offset * 60000))
      .filter(candidate => Object.keys(target).every(key => partsAt(candidate, tz)[key] === target[key]))
      .sort((a, b) => a - b);
    if (!candidates.length) {
      throw new RangeError('Это местное время не существует из-за перехода часового пояса. Выберите другое время.');
    }
    if (candidates.length > 1) {
      if (fold === 0 || fold === '0') return candidates[0].toISOString();
      if (fold === 1 || fold === '1') return candidates[candidates.length - 1].toISOString();
      const policy = String(ambiguousPolicy || 'reject').toLowerCase();
      if (policy === 'earlier') return candidates[0].toISOString();
      if (policy === 'later') return candidates[candidates.length - 1].toISOString();
      throw new RangeError('Это местное время встречается дважды. Укажите первое или второе вхождение.');
    }
    return candidates[0].toISOString();
  }

  /**
   * Extract date/time parts of a UTC instant in specified IANA timezone.
   */
  function getPartsInTz(isoZ, timeZone) {
    if (!isoZ) return null;
    const tz = (timeZone && timeZone.trim()) ? timeZone.trim() : getViewerTz();
    
    const d = parseInstant(isoZ);
    if (!d) return null;

    try {
      const formatter = new Intl.DateTimeFormat('en-CA', {
        timeZone: tz,
        year: 'numeric', month: '2-digit', day: '2-digit',
        hour: '2-digit', minute: '2-digit', second: '2-digit',
        hourCycle: 'h23'
      });
      const parts = Object.fromEntries(formatter.formatToParts(d).map(p => [p.type, p.value]));
      let h = parseInt(parts.hour, 10);
      if (h === 24) h = 0;
      const min = parseInt(parts.minute, 10);
      const dateStr = `${parts.year}-${parts.month}-${parts.day}`;
      const timeStr = `${pad2(h)}:${pad2(min)}`;
      return {
        year: parseInt(parts.year, 10),
        month: parseInt(parts.month, 10),
        day: parseInt(parts.day, 10),
        hour: h,
        minute: min,
        dateStr: dateStr,
        timeStr: timeStr,
        date: dateStr,
        time: timeStr,
        grid_top: h * 60 + min,
        isoZ: d.toISOString()
      };
    } catch (e) {
      // Fallback
      return {
        year: d.getUTCFullYear(),
        month: d.getUTCMonth() + 1,
        day: d.getUTCDate(),
        hour: d.getUTCHours(),
        minute: d.getUTCMinutes(),
        dateStr: d.toISOString().substring(0, 10),
        timeStr: `${pad2(d.getUTCHours())}:${pad2(d.getUTCMinutes())}`,
        grid_top: d.getUTCHours() * 60 + d.getUTCMinutes(),
        isoZ: d.toISOString()
      };
    }
  }

  /**
   * Format UTC instant in viewer's IANA timezone.
   */
  function formatUtcInTz(isoZ, timeZone, options) {
    if (!isoZ) return '—';
    const tz = (timeZone && timeZone.trim()) ? timeZone.trim() : getViewerTz();
    let d = parseInstant(isoZ);
    if (!d) return '—';

    const defaultOptions = {
      timeZone: tz,
      day: '2-digit',
      month: '2-digit',
      year: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
      hourCycle: 'h23'
    };
    const opts = Object.assign({}, defaultOptions, options || {});
    return new Intl.DateTimeFormat('ru-RU', opts).format(d);
  }

  function formatZonedDate(instant, timeZone, options) {
    const date = parseInstant(instant);
    if (!date) return '—';
    const zone = (timeZone && timeZone.trim()) ? timeZone.trim() : getViewerTz();
    return new Intl.DateTimeFormat('ru-RU', Object.assign({
      timeZone: zone, day: '2-digit', month: '2-digit', year: 'numeric'
    }, options || {})).format(date);
  }

  /**
   * Countdown text to UTC instant.
   */
  function formatCountdown(isoZ) {
    if (!isoZ) return '';
    const d = parseInstant(isoZ);
    if (!d) return '';
    const now = Date.now();
    const diffMs = d.getTime() - now;

    if (diffMs <= 0) {
      return 'Дедлайн прошёл';
    }
    const totalMin = Math.floor(diffMs / 60000);
    const days = Math.floor(totalMin / (24 * 60));
    const hours = Math.floor((totalMin % (24 * 60)) / 60);
    const mins = totalMin % 60;

    if (days > 0) {
      return `${days} д. ${hours} ч.`;
    }
    if (hours > 0) {
      return `${hours} ч. ${mins} мин.`;
    }
    return `${mins} мин.`;
  }

  function formatZonedTimeRange(startIso, endIso, timeZone, options) {
    const start = parseInstant(startIso);
    const end = parseInstant(endIso);
    if (!start || !end) return '—';
    const zone = (timeZone && timeZone.trim()) ? timeZone.trim() : getViewerTz();
    const startDate = new Intl.DateTimeFormat('en-CA', {timeZone: zone, year: 'numeric', month: '2-digit', day: '2-digit'}).format(start);
    const endDate = new Intl.DateTimeFormat('en-CA', {timeZone: zone, year: 'numeric', month: '2-digit', day: '2-digit'}).format(end);
    const dateText = (instant) => new Intl.DateTimeFormat('ru-RU', {
      timeZone: zone, day: '2-digit', month: '2-digit', year: 'numeric'
    }).format(instant);
    const timeText = (instant) => new Intl.DateTimeFormat('ru-RU', {
      timeZone: zone, hour: '2-digit', minute: '2-digit', hourCycle: 'h23'
    }).format(instant);
    const startOffset = formatMoscowOffset(start, zone);
    const endOffset = formatMoscowOffset(end, zone);
    const includeDate = !options || options.includeDate !== false;
    if (startDate !== endDate) {
      return `${dateText(start)}, ${timeText(start)} (${startOffset}) – ${dateText(end)}, ${timeText(end)} (${endOffset})`;
    }
    const prefix = includeDate ? `${dateText(start)}, ` : '';
    const offset = startOffset === endOffset ? startOffset : `${startOffset}→${endOffset}`;
    return `${prefix}${timeText(start)}–${timeText(end)} (${offset})`;
  }

  let lastClockMinuteKey = null;
  let clockMinuteTimer = null;
  let clockPollTimer = null;

  function formatBadgeTime(now, zone) {
    return new Intl.DateTimeFormat('ru-RU', {
      timeZone: zone,
      hour: '2-digit',
      minute: '2-digit',
      hourCycle: 'h23',
    }).format(now);
  }

  function updateTimezoneBadges(nowArg) {
    const now = nowArg instanceof Date ? nowArg : new Date();
    const zone = getViewerTz();
    const localTime = formatBadgeTime(now, zone);
    const offset = formatMoscowOffset(now.toISOString(), zone);
    const title = timezoneExplanation(zone, now.toISOString());
    document.querySelectorAll('[data-timezone-badge]').forEach(badge => {
      const value = badge.querySelector('[data-timezone-badge-value]');
      if (value) {
        value.textContent = `${localTime} (${offset})`;
      }
      badge.title = title;
    });
    lastClockMinuteKey = `${zone}|${localTime}`;
    return { now, zone, localTime, offset };
  }

  function emitClockTick(now, zone, localTime) {
    window.dispatchEvent(new CustomEvent('boostudy:clock-tick', {
      detail: {
        nowIso: now.toISOString(),
        timestamp: now.getTime(),
        zone: zone,
        timeText: localTime,
      },
    }));
  }

  function scheduleNextMinuteTick() {
    if (clockMinuteTimer) {
      window.clearTimeout(clockMinuteTimer);
      clockMinuteTimer = null;
    }
    const now = new Date();
    const msIntoMinute = now.getSeconds() * 1000 + now.getMilliseconds();
    const delay = Math.max(250, 60050 - msIntoMinute);
    clockMinuteTimer = window.setTimeout(function() {
      syncClock(true);
      scheduleNextMinuteTick();
    }, delay);
  }

  function syncClock(emitEvenIfUnchanged) {
    const now = new Date();
    const zone = getViewerTz();
    const localTime = formatBadgeTime(now, zone);
    const key = `${zone}|${localTime}`;
    const changed = key !== lastClockMinuteKey;
    updateTimezoneBadges(now);
    if (changed || emitEvenIfUnchanged) {
      emitClockTick(now, zone, localTime);
    }
  }

  function startClockSync() {
    updateTimezoneBadges(new Date());
    scheduleNextMinuteTick();
    if (!clockPollTimer) {
      clockPollTimer = window.setInterval(function() {
        syncClock(false);
      }, 15000);
    }
  }

  window.BooTimezone = {
    getViewerTz: getViewerTz,
    setViewerTz: setViewerTz,
    localToUtcIso: localToUtcIso,
    getPartsInTz: getPartsInTz,
    formatUtcInTz: formatUtcInTz,
    formatZonedDate: formatZonedDate,
    formatCountdown: formatCountdown,
    parseInstant: parseInstant,
    formatMoscowOffset: formatMoscowOffset,
    timezoneExplanation: timezoneExplanation,
    formatZonedTimeRange: formatZonedTimeRange,
    refreshTimezoneBadges: function() { return updateTimezoneBadges(new Date()); },
    formatZonedTime: function(instant, timeZone, options) {
      const date = parseInstant(instant);
      if (!date) return '—';
      const formatted = formatUtcInTz(date, timeZone, Object.assign({
        day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit'
      }, options || {}));
      return `${formatted} (${formatMoscowOffset(date, timeZone)})`;
    },
  };
  window.addEventListener('boostudy:timezone-changed', function() {
    const snap = updateTimezoneBadges(new Date());
    scheduleNextMinuteTick();
    emitClockTick(snap.now, snap.zone, snap.localTime);
  });
  document.addEventListener('visibilitychange', function() {
    if (document.visibilityState === 'visible') {
      syncClock(true);
      scheduleNextMinuteTick();
    }
  });
  window.addEventListener('focus', function() {
    syncClock(false);
  });
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', startClockSync, {once: true});
  } else {
    startClockSync();
  }
})(window);
