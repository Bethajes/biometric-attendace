import { useEffect, useState } from 'react';
import {
  approvePayrollPeriod,
  calculatePayrollPeriod,
  closePayrollPeriod,
  createPayrollPeriod,
  getPayrollPeriod,
  listPayrollPeriods,
  listPayrollRuns,
  payPayrollPeriod,
  payrollCsvExportUrl,
  payrollJsonExportUrl,
  payrollSummary,
  previewPayrollPeriod,
} from '../api/payroll.js';
import { Card, DataTable, EmptyState, Spinner, StatCard } from '../components/common/ui.jsx';
import StatusBadge from '../components/common/StatusBadge.jsx';
import { useAuth } from '../context/AuthContext.jsx';
import { useToast } from '../context/ToastContext.jsx';

function money(value, currency = 'ETB') {
  if (value === null || value === undefined) return '—';
  return `${Number(value).toLocaleString(undefined, { minimumFractionDigits: 2 })} ${currency}`;
}

export default function PayrollPage() {
  const [summary, setSummary] = useState(null);
  const [periods, setPeriods] = useState([]);
  const [runs, setRuns] = useState(null);
  const [periodFilter, setPeriodFilter] = useState('');
  const [periodDetail, setPeriodDetail] = useState(null);
  const [actionBusy, setActionBusy] = useState(false);
  const [page, setPage] = useState(1);
  const [count, setCount] = useState(0);
  const toast = useToast();
  const { user } = useAuth();
  const canManage = ['admin', 'hr', 'payroll'].includes(user?.role);

  useEffect(() => {
    payrollSummary().then(setSummary).catch((err) => toast.error(err.message || 'Failed to load summary'));
    listPayrollPeriods().then((data) => setPeriods(data.results)).catch(() => {});
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    const params = { page };
    if (periodFilter) params.period = periodFilter;
    listPayrollRuns(params)
      .then((data) => {
        setRuns(data.results);
        setCount(data.count ?? data.results.length);
      })
      .catch((err) => toast.error(err.message || 'Failed to load payroll runs'));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [periodFilter, page]);

  useEffect(() => {
    if (!periodFilter) {
      setPeriodDetail(null);
      return;
    }
    let cancelled = false;
    getPayrollPeriod(periodFilter)
      .then((data) => {
        if (!cancelled) setPeriodDetail(data);
      })
      .catch((err) => {
        if (!cancelled) toast.error(err.message || 'Failed to load payroll period');
      });
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [periodFilter]);

  async function refreshPeriod() {
    if (periodFilter) {
      const data = await getPayrollPeriod(periodFilter);
      setPeriodDetail(data);
    }
    const params = { page };
    if (periodFilter) params.period = periodFilter;
    const data = await listPayrollRuns(params);
    setRuns(data.results);
    setCount(data.count ?? data.results.length);
    payrollSummary().then(setSummary).catch(() => {});
  }

  async function runPreview() {
    if (!periodFilter) return;
    setActionBusy(true);
    try {
      const data = await previewPayrollPeriod(periodFilter);
      setPeriodDetail({
        name: data.payroll.period.name,
        status: `${data.payroll.period.status} · preview (not saved)`,
        payroll: data.payroll,
      });
      toast.success(`Preview ready for ${data.count} employee${data.count === 1 ? '' : 's'} — nothing saved`);
    } catch (err) {
      toast.error(err.message || 'Failed to build payroll preview');
    } finally {
      setActionBusy(false);
    }
  }

  async function saveCalculation() {
    if (!periodFilter) return;
    setActionBusy(true);
    try {
      const data = await calculatePayrollPeriod(periodFilter);
      toast.success(`Calculated payroll for ${data.count} employee${data.count === 1 ? '' : 's'}`);
      await refreshPeriod();
    } catch (err) {
      toast.error(err.message || 'Failed to calculate payroll');
    } finally {
      setActionBusy(false);
    }
  }

  async function approvePeriod() {
    if (!periodFilter) return;
    setActionBusy(true);
    try {
      await approvePayrollPeriod(periodFilter);
      toast.success('Payroll approved');
      await refreshPeriod();
    } catch (err) {
      toast.error(err.message || 'Failed to approve payroll');
    } finally {
      setActionBusy(false);
    }
  }

  async function createPeriod() {
    const now = new Date();
    const year = window.prompt('Year', String(now.getFullYear()));
    if (!year) return;
    const month = window.prompt('Month (1-12)', String(now.getMonth() + 1));
    if (!month) return;
    setActionBusy(true);
    try {
      const period = await createPayrollPeriod({ year: Number(year), month: Number(month) });
      toast.success(`Created ${period.name}`);
      const data = await listPayrollPeriods();
      setPeriods(data.results);
      setPeriodFilter(String(period.id));
    } catch (err) {
      toast.error(err.message || 'Failed to create period');
    } finally {
      setActionBusy(false);
    }
  }

  async function closePeriod() {
    if (!window.confirm('Lock this payroll period? Payslips will be generated and values can no longer change.')) return;
    setActionBusy(true);
    try {
      const data = await closePayrollPeriod(periodFilter);
      toast.success(`Period locked — ${data.payslip_count} payslip${data.payslip_count === 1 ? '' : 's'} generated`);
      await refreshPeriod();
    } catch (err) {
      toast.error(err.message || 'Failed to lock period');
    } finally {
      setActionBusy(false);
    }
  }

  async function markPaid() {
    if (!window.confirm('Mark this period as PAID?')) return;
    setActionBusy(true);
    try {
      await payPayrollPeriod(periodFilter);
      toast.success('Period marked as paid');
      await refreshPeriod();
    } catch (err) {
      toast.error(err.message || 'Failed to mark paid');
    } finally {
      setActionBusy(false);
    }
  }

  if (!summary) return <Spinner />;

  const status = periodDetail?.status || '';
  const totals = periodDetail?.totals;

  return (
    <>
      <div className="grid-stats">
        <StatCard label={`Net — ${summary.month}/${summary.year}`} value={money(summary.net_total)} />
        <StatCard label="Gross" value={money(summary.gross_total)} />
        <StatCard label="Overtime" value={money(summary.overtime_total)} />
        <StatCard label="Bonuses" value={money(summary.bonus_total)} />
        <StatCard label="Payslips" value={summary.run_count} hint={`${summary.periods_ready} closed periods`} />
      </div>

      <Card
        title="Payroll Periods"
        actions={
          <div className="row">
            <select
              value={periodFilter}
              onChange={(event) => { setPage(1); setPeriodFilter(event.target.value); }}
              style={{ width: 220 }}
            >
              <option value="">Select period</option>
              {periods.map((period) => (
                <option key={period.id} value={period.id}>{period.name}</option>
              ))}
            </select>
            {canManage && (
              <button type="button" className="btn btn-primary btn-sm" disabled={actionBusy} onClick={createPeriod}>
                New Period
              </button>
            )}
            <button type="button" className="btn btn-primary btn-sm" disabled={!periodFilter || actionBusy} onClick={runPreview}>
              Preview
            </button>
            {canManage && (
              <>
                <button type="button" className="btn btn-sm" disabled={!periodFilter || actionBusy} onClick={saveCalculation}>
                  Calculate &amp; Save
                </button>
                {['OPEN', 'PROCESSING', 'DRAFT', 'HR_REVIEW', 'FINANCE_REVIEW'].includes(status) && (
                  <button type="button" className="btn btn-sm" disabled={!periodFilter || actionBusy} onClick={approvePeriod}>
                    Approve Payroll
                  </button>
                )}
                {status === 'APPROVED' && (
                  <button type="button" className="btn btn-sm" disabled={!periodFilter || actionBusy} onClick={closePeriod}>
                    Close &amp; Lock
                  </button>
                )}
                {status === 'LOCKED' && (
                  <button type="button" className="btn btn-sm" disabled={!periodFilter || actionBusy} onClick={markPaid}>
                    Mark Paid
                  </button>
                )}
              </>
            )}
            <a className={`btn btn-ghost btn-sm ${!periodFilter ? 'disabled' : ''}`} href={periodFilter ? payrollJsonExportUrl(periodFilter) : '#'} target="_blank" rel="noreferrer">
              JSON
            </a>
            <a className={`btn btn-ghost btn-sm ${!periodFilter ? 'disabled' : ''}`} href={periodFilter ? payrollCsvExportUrl(periodFilter) : '#'} target="_blank" rel="noreferrer">
              CSV
            </a>
          </div>
        }
      >
        <DataTable
          keyField="id"
          rows={periods}
          columns={[
            {
              key: 'name',
              header: 'Period',
              render: (row) => (
                <button
                  type="button"
                  className="btn-link"
                  style={{ padding: 0, border: 'none', background: 'none', color: 'inherit', cursor: 'pointer' }}
                  onClick={() => setPeriodFilter(String(row.id))}
                >
                  {row.name}
                </button>
              ),
            },
            { key: 'start_date', header: 'Start' },
            { key: 'end_date', header: 'End' },
            { key: 'payment_date', header: 'Pay Day', render: (row) => row.payment_date || '—' },
            { key: 'status', header: 'Status', render: (row) => <StatusBadge value={row.status} /> },
          ]}
          empty={<EmptyState title="No periods" message="Create the first payroll period with “New Period”." />}
        />
      </Card>

      {totals && (
        <Card title="Period Totals" subtitle={`${periodDetail.name} · ${periodDetail.payslip_count ?? 0} payslips`} className="section-gap">
          <div className="grid-stats">
            <StatCard label="Employees" value={totals.employees} />
            <StatCard label="Gross" value={money(totals.gross)} />
            <StatCard label="Net" value={money(totals.net)} />
            <StatCard label="Income Tax" value={money(totals.income_tax)} />
            <StatCard label="Pension (Employee)" value={money(totals.pension_employee)} />
            <StatCard label="Pension (Employer)" value={money(totals.pension_employer)} />
            <StatCard label="Overtime" value={money(totals.overtime)} />
            <StatCard label="Deductions" value={money(totals.total_deductions)} />
            <StatCard
              label="Hours Worked / Expected"
              value={`${Number(totals.worked_hours ?? 0).toLocaleString()} / ${Number(totals.expected_hours ?? 0).toLocaleString()}`}
              hint={`${Number(totals.overtime_hours ?? 0).toLocaleString()} OT hrs · ${Number(totals.absent_days ?? 0).toLocaleString()} absent days`}
            />
          </div>
        </Card>
      )}

      {periodDetail?.payroll && (
        <Card
          title="Payroll Preview"
          subtitle={`${periodDetail.name} · ${periodDetail.status}`}
          className="section-gap"
        >
          <DataTable
            keyField="payroll_id"
            rows={periodDetail.payroll.employees}
            columns={[
              { key: 'employee_name', header: 'Employee', render: (row) => (
                <span>
                  <strong>{row.employee_name}</strong>
                  <div className="muted" style={{ fontSize: '0.78rem' }}>{row.department || row.employee_code}</div>
                </span>
              ) },
              { key: 'worked_hours', header: 'Worked', render: (row) => row.attendance.worked_hours },
              { key: 'late_minutes', header: 'Late', render: (row) => row.attendance.late_minutes || '—' },
              { key: 'overtime_hours', header: 'OT Hours', render: (row) => row.attendance.overtime_hours },
              { key: 'bonus', header: 'Bonus', render: (row) => money(row.salary.bonus, row.currency) },
              { key: 'gross_salary', header: 'Gross', render: (row) => money(row.salary.gross_salary, row.currency) },
              { key: 'pension', header: 'Pension', render: (row) => money(row.salary.pension, row.currency) },
              { key: 'income_tax', header: 'Tax', render: (row) => money(row.salary.income_tax, row.currency) },
              { key: 'total_deductions', header: 'Deductions', render: (row) => money(row.salary.total_deductions, row.currency) },
              { key: 'net_salary', header: 'Net', render: (row) => <strong>{money(row.salary.net_salary, row.currency)}</strong> },
            ]}
            empty={<EmptyState title="No payroll rows" message="Run a preview or calculation for the selected period." />}
          />
        </Card>
      )}

      <Card
        title="Payslips"
        subtitle="Calculated and approved through Django payroll services."
        className="section-gap"
        actions={
          <select value={periodFilter} onChange={(event) => { setPage(1); setPeriodFilter(event.target.value); }} style={{ width: 200 }}>
            <option value="">All periods</option>
            {periods.map((period) => (
              <option key={period.id} value={period.id}>{period.name}</option>
            ))}
          </select>
        }
      >
        {!runs ? (
          <Spinner />
        ) : (
          <>
            <DataTable
              keyField="id"
              rows={runs}
              columns={[
                { key: 'employee_name', header: 'Employee', render: (row) => (
                  <span>
                    <strong>{row.employee_name}</strong>
                    <div className="muted mono" style={{ fontSize: '0.75rem' }}>{row.employee_code}</div>
                  </span>
                ) },
                { key: 'period_name', header: 'Period' },
                { key: 'basic_salary', header: 'Basic', render: (row) => money(row.basic_salary, row.currency) },
                { key: 'total_allowances', header: 'Allow.', render: (row) => money(row.total_allowances, row.currency) },
                { key: 'total_overtime', header: 'OT', render: (row) => money(row.total_overtime, row.currency) },
                { key: 'gross_salary', header: 'Gross', render: (row) => money(row.gross_salary, row.currency) },
                { key: 'total_deductions', header: 'Deduct.', render: (row) => money(row.total_deductions, row.currency) },
                { key: 'net_salary', header: 'Net', render: (row) => <strong>{money(row.net_salary, row.currency)}</strong> },
                { key: 'status', header: 'Status', render: (row) => <StatusBadge value={row.status} /> },
              ]}
              empty={<EmptyState title="No payslips" message="Run payroll for a period to generate payslips." />}
            />
            <div className="pagination">
              <span>page {page} of {Math.max(1, Math.ceil(count / 20))}</span>
              <button type="button" className="btn btn-ghost btn-sm" disabled={page <= 1} onClick={() => setPage((p) => p - 1)}>Prev</button>
              <button type="button" className="btn btn-ghost btn-sm" disabled={page >= Math.ceil(count / 20)} onClick={() => setPage((p) => p + 1)}>Next</button>
            </div>
          </>
        )}
      </Card>
    </>
  );
}
