/** TanStack Query hooks over the forms API. They need <QueryClientProvider> and <FormsProvider>. */
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import type { InstanceQuery, LookupQuery, RuntimeParams, TransitionBody } from "./api";
import { useFormsClient, useOptionalFormsClient } from "./FormsProvider";
import type { DataSource, FormValues, FormInstance, Option } from "./types";

export const formKeys = {
  all: ["forms"] as const,
  list: () => ["forms", "list"] as const,
  me: () => ["forms", "me"] as const,
  inbox: () => ["forms", "inbox"] as const,
  mine: (params: object = {}) => ["forms", "mine", params] as const,
  definition: (formId: string, version?: number) => ["forms", formId, "definition", version ?? "current"] as const,
  form: (formId: string) => ["forms", formId] as const,
  runtime: (formId: string, params: RuntimeParams) => ["forms", formId, "runtime", params] as const,
  instances: (formId: string, params: object = {}) => ["forms", formId, "instances", params] as const,
  workflow: (formId: string, instanceId: string) => ["forms", formId, "workflow", instanceId] as const,
  file: (fileId: string) => ["form-files", fileId] as const,
  options: (url: string) => ["form-options", url] as const,
  lookup: (connection: string, query: LookupQuery) => ["form-lookup", connection, query] as const,
  formConnections: () => ["form-connections"] as const,
};

export function useForms() {
  const client = useFormsClient();
  return useQuery({ queryKey: formKeys.list(), queryFn: client.listForms });
}

/** The caller as the form engine sees them: organisation, roles, groups, capabilities. */
export function useMe() {
  const client = useFormsClient();
  return useQuery({ queryKey: formKeys.me(), queryFn: client.getMe, staleTime: 5 * 60 * 1000 });
}

/** Steps waiting for the caller across forms. Polled, so the navigation badge stays current. */
export function useInbox() {
  const client = useFormsClient();
  return useQuery({ queryKey: formKeys.inbox(), queryFn: () => client.getInbox(200), refetchInterval: 60_000 });
}

export function useMyInstances(params: { state?: string; limit?: number } = {}) {
  const client = useFormsClient();
  return useQuery({ queryKey: formKeys.mine(params), queryFn: () => client.getMine(params) });
}

/**
 * The full definition, for designers: `version` picks one (designers pass the latest,
 * which may be a draft newer than the published one). Disabled until `formId` is known.
 */
export function useFormDefinition(formId: string | undefined, version?: number, options: { enabled?: boolean } = {}) {
  const client = useFormsClient();
  return useQuery({
    queryKey: formKeys.definition(formId ?? "", version),
    queryFn: () => client.getForm(formId as string, version),
    enabled: Boolean(formId) && options.enabled !== false,
    staleTime: Infinity,
  });
}

/** The form resolved for the signed-in user — a new instance, or an existing one. */
export function useRuntime(formId: string, params: RuntimeParams = {}, options: { enabled?: boolean } = {}) {
  const client = useFormsClient();
  return useQuery({
    queryKey: formKeys.runtime(formId, params),
    queryFn: () => client.getRuntime(formId, params),
    enabled: Boolean(formId) && options.enabled !== false,
    // A form being filled in must not be swapped out underneath the user.
    staleTime: Infinity,
    refetchOnWindowFocus: false,
    // Saving a new form gives it an id, which changes the query: keep showing the
    // form meanwhile. Render per form (`key={formId}`) so forms never mix.
    placeholderData: keepPreviousData,
  });
}

export function useInstances(formId: string, params: InstanceQuery = {}, options: { enabled?: boolean } = {}) {
  const client = useFormsClient();
  return useQuery({
    queryKey: formKeys.instances(formId, params),
    queryFn: () => client.listInstances(formId, params),
    enabled: Boolean(formId) && options.enabled !== false,
  });
}

export function useWorkflow(formId: string, instanceId: string | undefined) {
  const client = useFormsClient();
  return useQuery({
    queryKey: formKeys.workflow(formId, instanceId ?? ""),
    queryFn: () => client.getWorkflow(formId, instanceId as string),
    enabled: Boolean(instanceId),
  });
}

function useInvalidateForm(formId: string) {
  const queryClient = useQueryClient();
  return () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: formKeys.form(formId) }),
      // Any change of state can add to or clear someone's inbox.
      queryClient.invalidateQueries({ queryKey: formKeys.inbox() }),
      queryClient.invalidateQueries({ queryKey: ["forms", "mine"] }),
    ]);
}

/** Save a draft: creates the instance the first time (under `parentId`, for a sub-form record), updates it afterwards. */
export function useSaveInstance(formId: string, options: { parentId?: string } = {}) {
  const client = useFormsClient();
  const invalidate = useInvalidateForm(formId);
  return useMutation({
    mutationFn: ({ instanceId, data }: { instanceId?: string; data: FormValues }): Promise<FormInstance> =>
      instanceId ? client.updateInstance(formId, instanceId, data) : client.createInstance(formId, data, options.parentId),
    onSuccess: invalidate,
  });
}

/** Save and submit in one go. A new form is created as a draft first, so a rejected submit loses nothing. */
export function useSubmitInstance(formId: string, options: { onCreated?: (instance: FormInstance) => void; parentId?: string } = {}) {
  const client = useFormsClient();
  const invalidate = useInvalidateForm(formId);
  return useMutation({
    mutationFn: async ({ instanceId, data, comment }: { instanceId?: string; data: FormValues; comment?: string }) => {
      let id = instanceId;
      if (!id) {
        const created = await client.createInstance(formId, data, options.parentId);
        // Tell the caller before submitting: if the submit is rejected, the next
        // attempt must update this draft rather than create another one.
        options.onCreated?.(created);
        id = created.id;
      }
      return client.submitInstance(formId, id, { data, comment });
    },
    onSettled: invalidate,
  });
}

/** Delete an instance (a sub-form record, a draft) while it is still editable. */
export function useDeleteInstance(formId: string) {
  const client = useFormsClient();
  const invalidate = useInvalidateForm(formId);
  return useMutation({ mutationFn: (instanceId: string) => client.deleteInstance(formId, instanceId), onSuccess: invalidate });
}

export function useSamples(options: { enabled?: boolean } = {}) {
  const client = useFormsClient();
  return useQuery({ queryKey: ["forms", "samples"], queryFn: client.listSamples, staleTime: Infinity, enabled: options.enabled !== false });
}

/** Install a sample's forms; the form list changes, so it is refetched. */
export function useInstallSample() {
  const client = useFormsClient();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (name: string) => client.installSample(name),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: formKeys.list() }),
  });
}

export function useTransition(formId: string, instanceId: string) {
  const client = useFormsClient();
  const invalidate = useInvalidateForm(formId);
  return useMutation({
    mutationFn: ({ action, ...body }: TransitionBody & { action: string }) =>
      client.transition(formId, instanceId, action, body),
    onSuccess: invalidate,
  });
}

export function useUploadFiles() {
  const client = useFormsClient();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (files: File[]) => client.uploadFiles(files),
    onSuccess(refs, files) {
      // We already hold the bytes: no need to download what was just uploaded.
      refs.forEach((ref, index) => queryClient.setQueryData(formKeys.file(ref.id), files[index] as Blob));
    },
  });
}

/** An object URL for an uploaded image, fetched with the user's token. */
export function useFileUrl(fileId: string | undefined) {
  const client = useOptionalFormsClient();
  const query = useQuery({
    queryKey: formKeys.file(fileId ?? ""),
    queryFn: () => client!.getFileBlob(fileId as string),
    enabled: Boolean(fileId && client),
    staleTime: Infinity,
    gcTime: 5 * 60 * 1000,
  });
  const [url, setUrl] = useState<string>();
  useEffect(() => {
    if (!query.data) return setUrl(undefined);
    const objectUrl = URL.createObjectURL(query.data);
    setUrl(objectUrl);
    return () => URL.revokeObjectURL(objectUrl);
  }, [query.data]);
  return { url, isLoading: query.isLoading, isError: query.isError };
}

/** A data source's options: inline, or fetched from its API. */
export function useDataSourceOptions(source: DataSource | null | undefined): { options: Option[]; isLoading: boolean } {
  const client = useOptionalFormsClient();
  const url = source?.type === "api" ? (source.url ?? "") : "";
  const query = useQuery({
    queryKey: formKeys.options(url),
    queryFn: () => client!.fetchOptions(url, source?.valueKey, source?.labelKey),
    enabled: Boolean(url && client),
    staleTime: 5 * 60 * 1000,
  });
  if (url) return { options: query.data ?? [], isLoading: query.isLoading };
  return { options: source?.options ?? [], isLoading: false };
}

/**
 * Options of a `connection` data source: those matching `q` (once it is long
 * enough), or — with `ids` — the stored values, to show their labels.
 */
export function useLookup(
  source: DataSource | null | undefined,
  query: { q?: string; ids?: string[]; parent?: string | null },
  enabled = true,
) {
  const client = useOptionalFormsClient();
  const connection = source?.type === "connection" ? (source.connection ?? "") : "";
  const ids = query.ids?.filter(Boolean) ?? [];
  const q = (query.q ?? "").trim();
  const ready = ids.length > 0 || q.length >= (source?.minChars ?? 2);
  const params: LookupQuery = {
    resource: source?.resource ?? undefined,
    mode: source?.mode ?? "cache",
    limit: ids.length ? ids.length : (source?.limit ?? 20),
    ...(ids.length ? { ids } : { q }),
    parent: query.parent ?? undefined,
  };
  return useQuery({
    queryKey: formKeys.lookup(connection, params),
    queryFn: () => client!.lookup(connection, params),
    enabled: Boolean(enabled && connection && client && ready),
    staleTime: 60 * 1000,
    placeholderData: keepPreviousData,
    retry: false,
  });
}

/** Connections form fields can use — the form builder's picker. */
export function useFormConnections(enabled = true) {
  const client = useFormsClient();
  return useQuery({
    queryKey: formKeys.formConnections(),
    queryFn: client.listFormConnections,
    enabled,
    staleTime: 5 * 60 * 1000,
  });
}
