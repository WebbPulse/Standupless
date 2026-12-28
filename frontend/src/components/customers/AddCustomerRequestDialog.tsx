/**
 * The customer request dialog, opened from an issue or a project to add one or
 * from a request's menu to edit it: pick the customer who asked, or type a new
 * name to add one on the spot, paste what they said, and mark it important.
 * The picker opens on the first page of customers and asks the server for the
 * rest by name or domain as the name is typed.
 * Cmd or Ctrl and Enter saves it from anywhere in the dialog.
 */

import type React from 'react';
import { useMemo, useState } from 'react';
import { invalidateQueries } from '@webbpulse/api-client/react';
import { LuBuilding2 } from 'react-icons/lu';
import {
  createCustomer,
  createCustomerRequest,
  updateCustomerRequest,
} from '../../api/customers';
import {
  useCustomerPages,
  useCustomerSearch,
} from '../../hooks/useCustomerPages';
import { errorMessage } from '../../lib/errors';
import type {
  CustomerRead,
  CustomerRequestPatch,
  CustomerRequestRead,
  CustomerTargetKind,
} from '../../types/Api';
import { ErrorAlert } from '../ui/alert';
import Button from '../ui/button';
import Checkbox from '../ui/checkbox';
import Combobox from '../ui/combobox';
import Dialog from '../ui/dialog';

/** Props for AddCustomerRequestDialog: the issue or project being asked for. */
export interface AddCustomerRequestDialogProps {
  workspaceId: string;
  targetKind: CustomerTargetKind;
  targetId: string;
  /** The issue key or project name, shown in the dialog's heading. */
  targetLabel: string;
  /** The request being edited; unset files a new one. */
  request?: CustomerRequestRead | null;
  onClose: () => void;
  onAdded: (request: CustomerRequestRead) => void;
}

/** The dialog that files or edits a customer request. */
export const AddCustomerRequestDialog: React.FC<
  AddCustomerRequestDialogProps
> = ({
  workspaceId,
  targetKind,
  targetId,
  targetLabel,
  request = null,
  onClose,
  onAdded,
}) => {
  const [typed, setTyped] = useState('');
  const { customers: firstPage, queryKey } = useCustomerPages(
    workspaceId,
    true
  );
  const { customers: found } = useCustomerSearch(workspaceId, typed);
  const [added, setAdded] = useState<CustomerRead[]>([]);
  const [customerId, setCustomerId] = useState<string | null>(
    request?.customer_id ?? null
  );
  const [quote, setQuote] = useState(request?.body ?? '');
  const [important, setImportant] = useState(request?.important ?? false);
  const isEditing = request !== null;
  const [isSaving, setIsSaving] = useState(false);
  const [error, setError] = useState<unknown>(null);

  const known = useMemo(() => {
    const rows = new Map<string, CustomerRead>();
    for (const row of [...firstPage, ...found, ...added]) {
      if (!rows.has(row.customer_id)) rows.set(row.customer_id, row);
    }
    return [...rows.values()];
  }, [firstPage, found, added]);

  const pick = (id: string): void => {
    const row = known.find((customer) => customer.customer_id === id);
    if (row !== undefined) setAdded((current) => [...current, row]);
    setCustomerId(id);
  };

  const options = useMemo(
    () =>
      known.map((row) => ({
        value: row.customer_id,
        label: row.name,
        icon: <LuBuilding2 aria-hidden="true" className="h-3.5 w-3.5" />,
        detail: row.domains[0] ?? '',
        keywords: row.domains,
      })),
    [known]
  );

  const addCustomer = (text: string): void => {
    const name = text.trim();
    if (name === '' || isSaving) return;
    setIsSaving(true);
    setError(null);
    createCustomer(workspaceId, { name }).then(
      (customer) => {
        setIsSaving(false);
        setAdded((current) => [...current, customer]);
        setCustomerId(customer.customer_id);
        invalidateQueries(queryKey);
      },
      (failure: unknown) => {
        setIsSaving(false);
        setError(failure);
      }
    );
  };

  const submit = (): void => {
    if (customerId === null || isSaving) return;
    setIsSaving(true);
    setError(null);
    const body = quote.trim();
    const save = (): Promise<CustomerRequestRead> => {
      if (request === null) {
        return createCustomerRequest(workspaceId, targetKind, targetId, {
          customer_id: customerId,
          body,
          important,
        });
      }
      const patch: CustomerRequestPatch = {};
      if (customerId !== request.customer_id) patch.customer_id = customerId;
      if (body !== request.body) patch.body = body;
      if (important !== request.important) patch.important = important;
      return updateCustomerRequest(
        workspaceId,
        request.customer_id,
        request.request_id,
        patch
      );
    };
    save().then(
      (request) => {
        setIsSaving(false);
        invalidateQueries(queryKey);
        onAdded(request);
      },
      (failure: unknown) => {
        setIsSaving(false);
        setError(failure);
      }
    );
  };

  const chosen =
    known.find((row) => row.customer_id === customerId)?.name ??
    (request !== null && request.customer_id === customerId
      ? request.customer_name
      : null);

  return (
    <Dialog
      open
      title={isEditing ? 'Edit customer request' : 'Add customer request'}
      description={
        request !== null
          ? `The request from ${request.customer_name} for ${targetLabel}.`
          : `Record which customer asked for ${targetLabel}.`
      }
      size="md"
      onClose={onClose}
    >
      <div
        className="space-y-3"
        onKeyDown={(event) => {
          if (event.key === 'Enter' && (event.metaKey || event.ctrlKey)) {
            event.preventDefault();
            submit();
          }
        }}
      >
        {error !== null && (
          <ErrorAlert
            message={errorMessage(
              error,
              isEditing
                ? 'Could not save that request.'
                : 'Could not add that request.'
            )}
          />
        )}
        {chosen === null ? (
          <Combobox
            label="Customer"
            options={options}
            selected={[]}
            onSelect={pick}
            onQueryChange={setTyped}
            onCreate={addCustomer}
            createLabel={(text) => `Add customer "${text}"`}
            placeholder="Find or add a customer..."
            emptyMessage="No customers yet. Type a name to add one."
          />
        ) : (
          <div className="flex h-8 items-center gap-2 rounded-md border border-line bg-surface px-2.5 text-sm">
            <LuBuilding2
              aria-hidden="true"
              className="h-3.5 w-3.5 shrink-0 text-text-muted"
            />
            <span className="min-w-0 flex-1 truncate font-medium text-text">
              {chosen}
            </span>
            <Button
              variant="ghost"
              size="sm"
              onClick={() => {
                setCustomerId(null);
              }}
            >
              Change
            </Button>
          </div>
        )}
        <textarea
          aria-label="What the customer said"
          placeholder="Paste what the customer said (optional)"
          rows={4}
          maxLength={5000}
          value={quote}
          onChange={(event) => {
            setQuote(event.target.value);
          }}
          className="w-full resize-none rounded-md border border-line bg-transparent px-2.5 py-2 text-sm text-text placeholder:text-text-faint focus:border-accent focus:outline-none"
        />
        <Checkbox
          label="Mark as important"
          checked={important}
          onChange={(event) => {
            setImportant(event.target.checked);
          }}
        />
        <div className="flex items-center justify-end gap-2 border-t border-line pt-3">
          <Button variant="secondary" size="sm" onClick={onClose}>
            Cancel
          </Button>
          <Button
            variant="primary"
            size="sm"
            disabled={customerId === null || isSaving}
            onClick={submit}
          >
            {isSaving
              ? isEditing
                ? 'Saving'
                : 'Adding'
              : isEditing
                ? 'Save changes'
                : 'Add request'}
          </Button>
        </div>
      </div>
    </Dialog>
  );
};

export default AddCustomerRequestDialog;
