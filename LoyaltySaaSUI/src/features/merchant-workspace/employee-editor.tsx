import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useWatch } from 'react-hook-form'
import { useTranslation } from 'react-i18next'
import { Link, useParams } from 'react-router'
import { toast } from 'sonner'
import * as z from 'zod/mini'
import { LoadingButton } from '@/components/shared/loading-button'
import { UnsavedChanges } from '@/components/shared/unsaved-changes'
import { ConfirmDialog } from '@/components/ui/alert-dialog'
import { Button } from '@/components/ui/button'
import { validEntityId } from '@/features/auth/contracts'
import { FormFailure } from '@/features/auth/form-controls'
import { accountFields } from '@/features/auth/profile-schema'
import { newPassword } from '@/features/auth/schemas'
import { NewPasswordField, OwnerInputs } from '@/features/merchants/form-fields'
import { ownerPasswordSchema, ownerSchema } from '@/features/merchants/forms'
import { QuerySection } from '@/features/subscriptions/list-ui'
import { normalizeApiError, type ApiError } from '@/lib/api/errors'
import { mapFieldErrors, useSubmissionLock, useValidatedForm } from '@/lib/forms'
import {
  branchName,
  hasCoverage,
  useBranchSubscription,
  useOwnerApi,
  useOwnerBranch,
  useOwnerEntitlement,
  type Schema,
} from './api'
import { BranchChoices } from './branch-selector'
import { InvalidBranch } from './presentation'

type Employee = Schema['IdentityResponse']
type Account = Pick<Employee, 'full_name' | 'username' | 'email'>
const accountKeys = ['full_name', 'username', 'email'] as const
const creationSchema = z
  .object({
    ...accountFields,
    password: newPassword,
    confirmation: newPassword,
    branch_id: z.string().check(z.refine(validEntityId, 'validation.required')),
  })
  .check(
    z.refine((value) => value.password === value.confirmation, {
      path: ['confirmation'],
      error: 'auth.passwordMismatch',
    }),
  )
const employeePath = '/merchant/employees'

export function CreateEmployee() {
  const { t } = useTranslation()
  const api = useOwnerApi()
  const branch = useOwnerBranch()
  const entitlement = useOwnerEntitlement()
  const cache = useQueryClient()
  const [createdId, setCreatedId] = useState<string>()
  const [error, setError] = useState<ApiError>()
  const lock = useSubmissionLock()
  const form = useValidatedForm(creationSchema, {
    full_name: '',
    username: '',
    email: '',
    password: '',
    confirmation: '',
    branch_id: branch.branchId ?? '',
  })
  const { errors, isDirty, isSubmitting } = form.formState
  const selected = useWatch({ control: form.control, name: 'branch_id' })
  const canEdit = hasCoverage(entitlement.data?.status)
  return (
    <div className="grid gap-4">
      <Link className="text-link underline" to={branch.link(employeePath)}>
        {t('workspace.ownerEmployees')}
      </Link>
      <h1 className="text-2xl font-bold">{t('owner.addEmployee')}</h1>
      <QuerySection query={entitlement}>
        {() =>
          createdId ? (
            <section className="account-card grid gap-3">
              <p role="status">{t('owner.employeeCreated')}</p>
              <Button asChild>
                <Link to={branch.link(`${employeePath}/${createdId}`)}>
                  {t('owner.viewEmployee')}
                </Link>
              </Button>
            </section>
          ) : !canEdit ? (
            <p role="status">{t('owner.readOnly')}</p>
          ) : (
            <section className="account-card">
              <UnsavedChanges dirty={isDirty} pending={isSubmitting} />
              <form
                className="grid gap-4"
                noValidate
                onSubmit={form.handleSubmit(({ full_name, username, email, password, branch_id }) =>
                  lock(async () => {
                    setError(undefined)
                    try {
                      const created = await api.request<Schema['UserResponse']>('/my/employees', {
                        method: 'POST',
                        data: { full_name, username, email, password, branch_id },
                      })
                      form.reset()
                      void cache.invalidateQueries({ queryKey: [...api.key, 'employees'] })
                      setCreatedId(created.id)
                    } catch (failure) {
                      const issue = normalizeApiError(failure)
                      if (
                        !mapFieldErrors(
                          issue,
                          [...accountKeys, 'password', 'branch_id'],
                          form.setError,
                        )
                      )
                        setError(issue)
                    }
                  }),
                )}
              >
                <OwnerInputs
                  bind={(key) => ({ field: form.register(key), error: errors[key]?.message })}
                />
                <NewPasswordField
                  label={t('auth.field.new_password')}
                  field={form.register('password')}
                  error={errors.password?.message}
                />
                <NewPasswordField
                  label={t('auth.field.password_confirmation')}
                  field={form.register('confirmation')}
                  error={errors.confirmation?.message}
                />
                <fieldset disabled={isSubmitting} className="grid min-w-0 gap-1">
                  <legend className="mb-1 font-semibold">{t('owner.assignedBranch')}</legend>
                  <BranchChoices
                    value={selected}
                    operational
                    onChange={(id) =>
                      form.setValue('branch_id', id, { shouldDirty: true, shouldValidate: true })
                    }
                  />
                  {errors.branch_id && (
                    <p role="alert" className="text-sm text-danger">
                      {t(errors.branch_id.message ?? 'validation.required')}
                    </p>
                  )}
                </fieldset>
                <FormFailure error={error} />
                <LoadingButton type="submit" pending={isSubmitting}>
                  {t('owner.addEmployee')}
                </LoadingButton>
              </form>
            </section>
          )
        }
      </QuerySection>
    </div>
  )
}

export function Component() {
  const { t } = useTranslation()
  const { employeeId } = useParams()
  const api = useOwnerApi()
  const branch = useOwnerBranch()
  const entitlement = useOwnerEntitlement()
  const query = useQuery<Employee, ApiError>({
    queryKey: [...api.key, 'employees', 'detail', employeeId],
    enabled: validEntityId(employeeId),
    queryFn: ({ signal }) => api.request(`/my/employees/${employeeId}`, { signal }),
  })
  if (!validEntityId(employeeId)) return <InvalidBranch />
  return (
    <div className="grid min-w-0 gap-4">
      <Link className="text-link underline" to={branch.link(employeePath)}>
        {t('workspace.ownerEmployees')}
      </Link>
      <QuerySection query={query}>
        {(employee) => (
          <>
            <h1 className="text-2xl font-bold">
              <bdi>{employee.full_name}</bdi>
            </h1>
            <QuerySection query={entitlement}>
              {(status) => (
                <EmployeeSettings
                  key={employee.id}
                  employee={employee}
                  readOnly={!hasCoverage(status.status)}
                />
              )}
            </QuerySection>
          </>
        )}
      </QuerySection>
    </div>
  )
}

function EmployeeSettings({ employee, readOnly }: { employee: Employee; readOnly: boolean }) {
  const { t } = useTranslation()
  const api = useOwnerApi()
  const cache = useQueryClient()
  const [error, setError] = useState<ApiError>()
  const [saving, setSaving] = useState(false)
  const lock = useSubmissionLock()
  const [branch, setBranch] = useState(employee.branch_id ?? '')
  const [permissions, setPermissions] = useState(employee.permissions ?? [])
  const currentPermissions = employee.permissions ?? []
  const permissionChanges =
    permissions.length !== currentPermissions.length ||
    permissions.some((code) => !currentPermissions.includes(code))
  const assigned = useBranchSubscription(employee.branch_id ?? undefined)
  const form = useValidatedForm(ownerSchema, {
    full_name: employee.full_name,
    email: employee.email,
    username: employee.username,
  })
  const { errors, isDirty, isSubmitting } = form.formState
  const path = `/my/employees/${employee.id}`

  async function save(update: () => Promise<void>) {
    if (readOnly) return
    await lock(async () => {
      setSaving(true)
      setError(undefined)
      try {
        await update()
        void cache.invalidateQueries({ queryKey: [...api.key, 'employees', 'list'] })
        toast.success(t('owner.employeeSaved'))
      } catch (failure) {
        if (!mapFieldErrors(normalizeApiError(failure), accountKeys, form.setError))
          setError(normalizeApiError(failure))
      } finally {
        setSaving(false)
      }
    })
  }

  function setAccount(value: Schema['UserResponse']) {
    cache.setQueryData([...api.key, 'employees', 'detail', employee.id], {
      ...value,
      permissions: employee.permissions,
    })
  }

  async function saveAccount(values: Account) {
    await save(async () => {
      const updated = await api.request<Schema['UserResponse']>(path, {
        method: 'PATCH',
        data: values,
      })
      setAccount(updated)
      form.reset({ full_name: updated.full_name, username: updated.username, email: updated.email })
    })
  }

  return (
    <>
      {readOnly && <p role="status">{t('owner.readOnly')}</p>}
      <section className="account-card grid gap-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="font-bold">
            {t('owner.accountStatus')}: {t(employee.is_active ? 'owner.enabled' : 'owner.disabled')}
          </h2>
          {!readOnly && (
            <ConfirmDialog
              trigger={
                <Button variant="outline" disabled={saving}>
                  {t(employee.is_active ? 'owner.deactivate' : 'owner.activate')}
                </Button>
              }
              title={t(employee.is_active ? 'owner.deactivate' : 'owner.activate')}
              description={t(employee.is_active ? 'owner.deactivateHelp' : 'owner.activateHelp')}
              confirmLabel={t('owner.confirm')}
              onConfirm={() =>
                void save(async () =>
                  setAccount(
                    await api.request(`${path}/status`, {
                      method: 'PUT',
                      data: { is_active: !employee.is_active },
                    }),
                  ),
                )
              }
            />
          )}
        </div>
        <FormFailure error={error} />
        <UnsavedChanges
          dirty={isDirty || branch !== employee.branch_id || permissionChanges}
          pending={saving}
        />
        <form className="grid gap-3" noValidate onSubmit={form.handleSubmit(saveAccount)}>
          <fieldset className="min-w-0" disabled={readOnly || saving}>
            <OwnerInputs
              bind={(key) => ({ field: form.register(key), error: errors[key]?.message })}
            />
          </fieldset>
          {!readOnly && (
            <LoadingButton type="submit" pending={isSubmitting} disabled={!isDirty || saving}>
              {t('actions.save')}
            </LoadingButton>
          )}
        </form>
      </section>
      <section className="account-card grid gap-3">
        <h2 className="font-bold">{t('owner.assignedBranch')}</h2>
        <QuerySection query={assigned}>
          {(value) => (
            <p dir="auto">
              {value ? branchName(value, api.language) : t('workspace.unavailableBranch')}
            </p>
          )}
        </QuerySection>
        {!readOnly && (
          <>
            <fieldset className="min-w-0" disabled={saving}>
              <legend className="sr-only">{t('owner.transfer')}</legend>
              <BranchChoices value={branch} operational onChange={setBranch} />
            </fieldset>
            <ConfirmDialog
              trigger={
                <Button
                  variant="outline"
                  disabled={saving || !branch || branch === employee.branch_id}
                >
                  {t('owner.transfer')}
                </Button>
              }
              title={t('owner.transfer')}
              description={t('owner.transferHelp')}
              confirmLabel={t('owner.confirm')}
              onConfirm={() =>
                void save(async () =>
                  setAccount(
                    await api.request(`${path}/branch`, {
                      method: 'PUT',
                      data: { branch_id: branch },
                    }),
                  ),
                )
              }
            />
          </>
        )}
      </section>
      <Permissions
        employee={employee}
        readOnly={readOnly}
        saving={saving}
        save={save}
        permissions={permissions}
        setPermissions={setPermissions}
        dirty={permissionChanges}
      />
      {!readOnly && <PasswordReset path={path} saving={saving} save={save} />}
    </>
  )
}

type Save = (update: () => Promise<void>) => Promise<void>

function Permissions({
  employee,
  readOnly,
  saving,
  save,
  permissions,
  setPermissions,
  dirty,
}: {
  employee: Employee
  readOnly: boolean
  saving: boolean
  save: Save
  permissions: string[]
  setPermissions: (value: string[]) => void
  dirty: boolean
}) {
  const { t } = useTranslation()
  const api = useOwnerApi()
  const cache = useQueryClient()
  const catalog = useQuery<Schema['AssignablePermission'][], ApiError>({
    queryKey: [...api.key, 'permission-catalog'],
    queryFn: ({ signal }) => api.request('/my/employees/assignable-permissions', { signal }),
  })
  return (
    <section className="account-card grid gap-3">
      <h2 className="font-bold">{t('owner.permissions')}</h2>
      <QuerySection query={catalog}>
        {(entries) => (
          <>
            {['branch', 'customers', 'loyalty', 'rewards'].map((group) => {
              const codes = entries.filter(({ code }) => code.split('.')[0] === group)
              return codes.length ? (
                <fieldset
                  key={group}
                  disabled={readOnly || saving}
                  className="grid gap-2 rounded border border-border p-3"
                >
                  <legend className="px-1 font-semibold">
                    {t(`owner.permissionGroup.${group}`)}
                  </legend>
                  {codes.map(({ code, name }) => (
                    <label key={code} className="flex min-h-8 items-center gap-2 text-sm">
                      <input
                        type="checkbox"
                        className="size-4"
                        checked={permissions.includes(code)}
                        onChange={(event) =>
                          setPermissions(
                            event.target.checked
                              ? [...permissions, code]
                              : permissions.filter((value) => value !== code),
                          )
                        }
                      />
                      <span>
                        {t(
                          code === 'loyalty.earn' && api.programType === 'STAMPS'
                            ? 'owner.action.earnStamps'
                            : `owner.permission.${code.replaceAll('.', '_')}`,
                          { defaultValue: name },
                        )}
                      </span>
                    </label>
                  ))}
                </fieldset>
              ) : null
            })}
            {!readOnly && (
              <ConfirmDialog
                trigger={<Button disabled={!dirty || saving}>{t('owner.savePermissions')}</Button>}
                title={t('owner.savePermissions')}
                description={t('owner.permissionHelp')}
                confirmLabel={t('owner.confirm')}
                onConfirm={() =>
                  void save(async () => {
                    const updated = await api.request<Employee>(
                      `/my/employees/${employee.id}/permissions`,
                      { method: 'PUT', data: { permissions } },
                    )
                    cache.setQueryData([...api.key, 'employees', 'detail', employee.id], updated)
                    setPermissions(updated.permissions ?? [])
                  })
                }
              />
            )}
          </>
        )}
      </QuerySection>
    </section>
  )
}

function PasswordReset({ path, save, saving }: { path: string; save: Save; saving: boolean }) {
  const { t } = useTranslation()
  const api = useOwnerApi()
  const [confirm, setConfirm] = useState(false)
  const form = useValidatedForm(ownerPasswordSchema, {
    new_password: '',
    password_confirmation: '',
  })
  const { errors, isSubmitting, isDirty } = form.formState
  const submit = form.handleSubmit((data) =>
    save(async () => {
      await api.request(`${path}/password`, { method: 'PUT', data })
      form.reset()
    }),
  )
  return (
    <section className="account-card grid gap-3">
      <h2 className="font-bold">{t('owner.resetPassword')}</h2>
      <form className="grid gap-3" noValidate onSubmit={form.handleSubmit(() => setConfirm(true))}>
        <NewPasswordField
          label={t('auth.field.new_password')}
          field={form.register('new_password')}
          error={errors.new_password?.message}
        />
        <NewPasswordField
          label={t('auth.field.password_confirmation')}
          field={form.register('password_confirmation')}
          error={errors.password_confirmation?.message}
        />
        <LoadingButton type="submit" pending={isSubmitting} disabled={saving || !isDirty}>
          {t('owner.resetPassword')}
        </LoadingButton>
      </form>
      <ConfirmDialog
        open={confirm}
        onCancel={() => setConfirm(false)}
        title={t('owner.resetPassword')}
        description={t('owner.resetPasswordHelp')}
        confirmLabel={t('owner.confirm')}
        onConfirm={() => {
          setConfirm(false)
          void submit()
        }}
      />
    </section>
  )
}
