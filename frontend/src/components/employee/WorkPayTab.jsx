import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { getWorkPayConfig, updateWorkPayConfig } from '../../api/employees.js';
import { computeSalaryPreview } from '../../api/salaries.js';
import { Card, EmptyState, Spinner } from '../common/ui.jsx';
import { useAuth } from '../../context/AuthContext.jsx';
import { useToast } from '../../context/ToastContext.jsx';

const WEEKDAYS = [
  ['monday', 'Mon'], ['tuesday', 'Tue'], ['wednesday', 'Wed'], ['thursday', 'Thu'],
  ['friday', 'Fri'], ['saturday', 'Sat'], ['sunday', 'Sun'],
];

const EMPTY_FORM = {
  employment_type: '',
  payment_type: 'MONTHLY',
  source_value: '',
  start_time: '09:00',
  end_time: '17:00',
  break_minutes: 60,
  working_days: {
    monday: true, tuesday: true, wednesday: true, thursday: true,
    friday: true, saturday: false, sunday: false,
  },
  bonus_eligible: true,
  overtime_eligible: true,
  pension_eligible: true,
  apply_attendance_deductions: true,
  tax_category: 'STANDARD',
  tax_rule_set: '',
};

/** Build the PUT payload. Only authoritative inputs travel; Django derives the rest. */
function buildPayload(form) {
  return {
    employment_type: form.employment_type || undefined,
    payment_type: form.payment_type,
    source_value: form.source_value,
    start_time: form.start_time,
    end_time: form.end_time,
    break_minutes: Number(form.break_minutes) || 0,
    working_days: form.working_days,
    bonus_eligible: form.bonus_eligible,
    overtime_eligible: form.overtime_eligible,
    pension_eligible: form.pension_eligible,
    apply_attendance_deductions: form.apply_attendance_deductions,
    tax_category: form.tax_category || undefined,
    tax_rule_set: form.tax_rule_set === '' ? null : Number(form.tax_rule_set),
  };
}

export default function WorkPayTab({ employee }) {
  const toast = useToast();
  const { user } = useAuth();
  const canEdit = user?.role === 'admin' || user?.role === 'hr';

  const [config, setConfig] = useState(null);
  const [form, setForm] = useState(EMPTY_FORM);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [derived, setDerived] = useState(null);

  // Keep a ref of the latest form for the debounced preview without
  // re-triggering it on every keystroke.
  const formRef = useRef(form);
  formRef.current = form;

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    getWorkPayConfig(employee.id)
      .then((data) => {
        if (cancelled) return;
        setConfig(data);
        setForm((current) => ({
          ...current,
          employment_type: data.employee.employment_type || current.employment_type,
          payment_type: data.profile?.payment_type ?? current.payment_type,
          source_value:
            data.profile?.monthly_salary && data.profile.payment_type === 'MONTHLY'
              ? String(data.profile.monthly_salary)
              : data.profile?.daily_rate && data.profile.payment_type === 'DAILY'
                ? String(data.profile.daily_rate)
                : data.profile?.hourly_rate && data.profile.payment_type === 'HOURLY'
                  ? String(data.profile.hourly_rate)
                  : current.source_value,
          start_time: data.schedule.start_time ? data.schedule.start_time.slice(0, 5) : current.start_time,
          end_time: data.schedule.end_time ? data.schedule.end_time.slice(0, 5) : current.end_time,
          working_days: data.schedule.id
            ? Object.fromEntries(WEEKDAYS.map(([key]) => [key, Boolean(data.schedule.working_days[key])]))
            : current.working_days,
          bonus_eligible: data.profile?.bonus_eligible ?? current.bonus_eligible,
          overtime_eligible: data.profile?.overtime_eligible ?? current.overtime_eligible,
          pension_eligible: data.profile?.pension_eligible ?? current.pension_eligible,
          apply_attendance_deductions:
            data.profile?.apply_attendance_deductions ?? current.apply_attendance_deductions,
          tax_category: data.profile?.tax_category ?? current.tax_category,
        }));
      })
      .catch((err) => toast.error(err.message || 'Failed to load Work & Pay'))
      .finally(() => !cancelled && setLoading(false));
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [employee.id]);

  const scheduleMath = useMemo(() => {
    const [sh, sm] = String(form.start_time || '0:0').split(':').map(Number);
    const [eh, em] = String(form.end_time || '0:0').split(':').map(Number);
    const spanMinutes = eh * 60 + em - (sh * 60 + sm);
    const daysPerWeek = Object.values(form.working_days).filter(Boolean).length;
    return { spanHours: spanMinutes / 60, daysPerWeek, validSpan: spanMinutes > 0 };
  }, [form.start_time, form.end_time, form.working_days]);

  // Live derived values: debounced so typing stays snappy; math runs on Django.
  useEffect(() => {
    if (!scheduleMath.validSpan || !form.source_value || Number(form.source_value) <= 0) {
      setDerived(null);
      return undefined;
    }
    const timer = setTimeout(() => {
      computeSalaryPreview({
        payment_type: form.payment_type,
        source_value: form.source_value,
        hours_per_day: scheduleMath.spanHours,
        break_minutes: Number(form.break_minutes) || 0,
        days_per_week: scheduleMath.daysPerWeek,
      })
        .then(setDerived)
        .catch(() => setDerived(null));
    }, 400);
    return () => clearTimeout(timer);
  }, [
    form.payment_type,
    form.source_value,
    form.break_minutes,
    scheduleMath.spanHours,
    scheduleMath.daysPerWeek,
    scheduleMath.validSpan,
  ]);

  const save = useCallback(
    async (event) => {
      event.preventDefault();
      setSaving(true);
      try {
        const updated = await updateWorkPayConfig(employee.id, buildPayload(formRef.current));
        setConfig(updated);
        toast.success('Work & Pay saved — rates and schedule recalculated server-side.');
      } catch (err) {
        toast.error(err.message || err.data?.error || 'Save failed');
      } finally {
        setSaving(false);
      }
    },
    [employee.id, toast],
  );

  if (loading) return <Spinner />;
  if (!config) return <EmptyState title="Not available" message="Work & Pay configuration could not be loaded." />;

  const setField = (key, value) => setForm((current) => ({ ...current, [key]: value }));
  const setDay = (key, value) =>
    setForm((current) => ({ ...current, working_days: { ...current.working_days, [key]: value } }));

  const money = (value) =>
    value === null || value === undefined || value === ''
      ? '—'
      : Number(value).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });

  return (
    <form onSubmit={save} className="workpay-grid">
      <div style={{ display: 'grid', gap: 16 }}>
        <Card title="Employment & Salary" subtitle="One source value per payment basis — everything else is derived by payroll.">
          <div className="form-grid">
            <label className="field">
              Employment type
              <select
                value={form.employment_type}
                onChange={(e) => setField('employment_type', e.target.value)}
                disabled={!canEdit}
              >
                <option value="">— keep current —</option>
                {(config.options.employment_types || []).map((value) => (
                  <option key={value} value={value}>{value.replaceAll('_', ' ')}</option>
                ))}
              </select>
            </label>
            <label className="field">
              Payment basis
              <select
                value={form.payment_type}
                onChange={(e) => setField('payment_type', e.target.value)}
                disabled={!canEdit}
              >
                {(config.options.payment_types || []).map((value) => (
                  <option key={value} value={value}>{value}</option>
                ))}
              </select>
            </label>
            <label className="field">
              {form.payment_type === 'MONTHLY' ? 'Monthly salary' : form.payment_type === 'DAILY' ? 'Daily rate' : 'Hourly rate'} (ETB)
              <input
                type="number"
                min="0.01"
                step="0.01"
                required={canEdit}
                value={form.source_value}
                onChange={(e) => setField('source_value', e.target.value)}
                disabled={!canEdit}
              />
            </label>
          </div>
        </Card>

        <Card title="Work Schedule" subtitle="Shift times feed attendance lateness and expected-hours calculations.">
          <div className="form-grid">
            <label className="field">
              Work start
              <input type="time" value={form.start_time} onChange={(e) => setField('start_time', e.target.value)} disabled={!canEdit} required />
            </label>
            <label className="field">
              Work end
              <input type="time" value={form.end_time} onChange={(e) => setField('end_time', e.target.value)} disabled={!canEdit} required />
            </label>
            <label className="field">
              Break (minutes)
              <input
                type="number"
                min="0"
                max="240"
                value={form.break_minutes}
                onChange={(e) => setField('break_minutes', e.target.value)}
                disabled={!canEdit}
              />
            </label>
          </div>
          <div className="row" style={{ gap: 8, marginTop: 12, flexWrap: 'wrap' }}>
            {WEEKDAYS.map(([key, label]) => (
              <label key={key} className={`day-chip ${form.working_days[key] ? 'on' : ''}`}>
                <input
                  type="checkbox"
                  checked={form.working_days[key]}
                  onChange={(e) => setDay(key, e.target.checked)}
                  disabled={!canEdit}
                />
                {label}
              </label>
            ))}
          </div>
          <p className="stat-hint" style={{ marginTop: 10 }}>
            {scheduleMath.daysPerWeek} day(s)/week ·{' '}
            {scheduleMath.validSpan ? `${scheduleMath.spanHours.toFixed(2)}h span` : 'invalid time range'}
          </p>
        </Card>

        <Card title="Payroll Rules">
          <div className="toggle-grid">
            {[
              ['overtime_eligible', 'Overtime pay eligible'],
              ['bonus_eligible', 'Bonus eligible'],
              ['pension_eligible', 'Pension eligible'],
              ['apply_attendance_deductions', 'Apply attendance deductions'],
            ].map(([key, label]) => (
              <label key={key} className="toggle-row">
                <input
                  type="checkbox"
                  checked={Boolean(form[key])}
                  onChange={(e) => setField(key, e.target.checked)}
                  disabled={!canEdit}
                />
                {label}
              </label>
            ))}
            <label className="field">
              Tax category
              <select value={form.tax_category} onChange={(e) => setField('tax_category', e.target.value)} disabled={!canEdit}>
                {(config.options.tax_categories || []).map((value) => (
                  <option key={value} value={value}>{value}</option>
                ))}
              </select>
            </label>
            <label className="field">
              Tax rule set
              <select value={form.tax_rule_set} onChange={(e) => setField('tax_rule_set', e.target.value)} disabled={!canEdit}>
                <option value="">Default (active)</option>
                {(config.options.tax_rule_sets || []).map((ruleSet) => (
                  <option key={ruleSet.id} value={ruleSet.id}>{ruleSet.name}</option>
                ))}
              </select>
            </label>
          </div>
          <p className="stat-hint" style={{ marginTop: 8 }}>
            {form.overtime_eligible
              ? 'Non-exempt: overtime hours are paid using the active overtime rule set.'
              : 'Exempt: overtime hours are still tracked, but no extra pay is calculated.'}
          </p>
          {canEdit && (
            <button type="submit" className="btn btn-primary" style={{ marginTop: 14 }} disabled={saving}>
              {saving ? 'Saving…' : 'Save Work & Pay'}
            </button>
          )}
        </Card>
      </div>

      <Card
        title="Calculated"
        subtitle="Read-only — computed by Django with the exact persist-time math."
        className="derived-card"
      >
        {!config.profile && !derived ? (
          <EmptyState title="Nothing to derive yet" message="Enter a salary amount and schedule above." />
        ) : (
          <>
            <h3 className="derived-heading">Salary equivalents</h3>
            <dl className="kv-list">
              <div><dt>Hourly</dt><dd>{money(derived?.hourly_rate ?? config.profile?.hourly_rate)}</dd></div>
              <div><dt>Daily</dt><dd>{money(derived?.daily_equivalent ?? config.profile?.daily_rate)}</dd></div>
              <div><dt>Weekly</dt><dd>{money(derived?.weekly_equivalent ?? config.profile?.weekly_salary)}</dd></div>
              <div><dt>Monthly</dt><dd>{money(derived?.monthly_equivalent ?? config.profile?.monthly_salary)}</dd></div>
            </dl>
            <h3 className="derived-heading">Expected hours</h3>
            <dl className="kv-list">
              <div><dt>Per day</dt><dd>{money(derived?.expected_daily_hours ?? config.profile?.expected_daily_hours)}h</dd></div>
              <div><dt>Per week</dt><dd>{money(derived?.expected_weekly_hours ?? config.profile?.expected_weekly_hours)}h</dd></div>
              <div><dt>Per month</dt><dd>{money(derived?.expected_monthly_hours ?? config.profile?.expected_monthly_hours)}h</dd></div>
            </dl>
            <p className="stat-hint">Currency ETB · effective from {config.profile?.effective_from || 'next save'}</p>
          </>
        )}
      </Card>
    </form>
  );
}
