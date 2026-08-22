"""Payroll URLs.

The React SPA owns the payroll workflow; legacy Django template routes
redirect to their SPA equivalents. The printable payslip page and the
audit trail remain server-rendered (no React equivalent yet).
"""
from django.urls import path
from django.views.generic import RedirectView

from . import views

APP = '/app/payroll'


def _redirect(spa_path):
    return RedirectView.as_view(url=f'{APP}{spa_path}', permanent=False)


urlpatterns = [
    path('', _redirect(''), name='payroll_dashboard'),

    path('salaries/', _redirect('/salaries'), name='payroll_salary_list'),
    path('salaries/add/', _redirect('/salaries'), name='payroll_salary_add'),
    path('salaries/<int:pk>/', _redirect('/salaries'), name='payroll_salary_detail'),
    path('salaries/<int:pk>/edit/', _redirect('/salaries'), name='payroll_salary_edit'),

    path('periods/', _redirect(''), name='payroll_period_list'),
    path('periods/add/', _redirect(''), name='payroll_period_add'),
    path('periods/<int:pk>/', _redirect(''), name='payroll_period_detail'),
    path('periods/<int:pk>/process/', _redirect(''), name='payroll_period_process'),
    path('periods/<int:pk>/action/', _redirect(''), name='payroll_period_action'),

    path('runs/', _redirect(''), name='payroll_list'),
    path('runs/<int:pk>/', _redirect(''), name='payroll_detail'),
    path('runs/<int:pk>/action/', _redirect(''), name='payroll_action'),

    # Printable payslip — kept server-side for print/verify workflows.
    path('payslips/<int:pk>/', views.PayslipDetailView.as_view(), name='payroll_payslip'),

    path('bonuses/', _redirect(''), name='payroll_bonus_list'),
    path('bonuses/add/', _redirect(''), name='payroll_bonus_add'),

    path('deductions/', _redirect(''), name='payroll_deduction_list'),
    path('deductions/add/', _redirect(''), name='payroll_deduction_add'),

    path('allowances/', _redirect(''), name='payroll_allowance_list'),
    path('allowances/add/', _redirect(''), name='payroll_allowance_add'),

    path('reports/', _redirect(''), name='payroll_reports'),
    path('preview/', _redirect(''), name='payroll_preview_json'),

    # Forensic audit trail — still server-rendered (no React equivalent yet).
    path('audit/', views.PayrollAuditListView.as_view(), name='payroll_audit'),
]
