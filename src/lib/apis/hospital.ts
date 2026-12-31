import { WEBUI_API_BASE_URL } from '$lib/constants';

export type Resident = {
	id: string;
	hospital_id: string;
	number: string;
	name: string;
	chat_id: string;
	revision: number;
	deleted_at: number | null;
	identity_hint?: string;
};
export type Feedback = { id: string; body: string; author: string; created_at: number };
export type ResidentDetail = Resident & { summary: string; revision: number; feedback: Feedback[] };
type SavedSummary = Pick<ResidentDetail, 'summary' | 'revision'>;
type OpenResult = {
	created: boolean;
	resident?: Resident;
	candidates?: Resident[];
	match_reason?: 'same_name' | 'number_conflict';
};
export type RecycleBin = { records: Resident[]; count: number; snapshot: string };
type PurgeResult = { request_id: string; purged_count: number; files_pending: number };

export async function hospitalRequest<T>(path: string, method = 'GET', body?: unknown): Promise<T> {
	const response = await fetch(`${WEBUI_API_BASE_URL}/hospital${path}`, {
		method,
		cache: 'no-store',
		headers: {
			Authorization: `Bearer ${localStorage.token}`,
			...(typeof window !== 'undefined' &&
			new URLSearchParams(window.location.search).get('hospital')
				? { 'X-Care-Hospital-ID': new URLSearchParams(window.location.search).get('hospital')! }
				: {}),
			...(body === undefined ? {} : { 'Content-Type': 'application/json' })
		},
		body: body === undefined ? undefined : JSON.stringify(body)
	});
	let result;
	try {
		result = await response.json();
	} catch {
		throw new Error('服务暂时无法返回完整数据，请稍后重试。');
	}
	if (!response.ok) {
		const validation = Array.isArray(result.detail);
		throw new Error(
			typeof result.detail === 'string'
				? result.detail
				: validation
					? '请检查填写的内容和长度'
					: '请求失败，请重试'
		);
	}
	return result as T;
}

export const searchResidents = (q = '', deleted = false) =>
	hospitalRequest<Resident[]>(`/residents?${new URLSearchParams({ q, deleted: String(deleted) })}`);

export async function readResidentDirectory(q: string) {
	const params = new URLSearchParams({ q, include_total: 'true' });
	const result = await hospitalRequest<{ records: Resident[]; total: number } | Resident[]>(
		`/residents?${params}`
	);
	// Older servers return only the capped rows. Never present that length as the total.
	return Array.isArray(result) ? { records: result, total: null } : result;
}

export type HospitalWorkspace = { id: string; name: string; knowledge_revision: number };
export const listHospitalWorkspaces = () => hospitalRequest<HospitalWorkspace[]>('/workspaces');
export type HospitalKnowledge = {
	id: string;
	title: string;
	body: string;
	kind: string;
	status: string;
	revision: number;
	author_name: string;
	conditions: string;
	sources: unknown[];
};
export const readHospitalKnowledge = (hospitalId: string) =>
	hospitalRequest<{
		revision: number;
		can_publish: boolean;
		items: HospitalKnowledge[];
	}>(`/workspaces/${encodeURIComponent(hospitalId)}/knowledge`);
export const proposeHospitalKnowledge = (
	hospitalId: string,
	body: { title: string; body: string; kind: string; conditions: string }
) =>
	hospitalRequest<HospitalKnowledge>(
		`/workspaces/${encodeURIComponent(hospitalId)}/knowledge`,
		'POST',
		body
	);
export const changeHospitalKnowledge = (
	hospitalId: string,
	entry: HospitalKnowledge,
	action: 'publish' | 'retire'
) =>
	hospitalRequest(
		`/workspaces/${encodeURIComponent(hospitalId)}/knowledge/${encodeURIComponent(entry.id)}/status`,
		'POST',
		{ revision: entry.revision, action, confirmed: true }
	);
export const readRecycleBin = () => hospitalRequest<RecycleBin>('/recycle-bin');
export const permanentlyDeleteResident = (record: Resident, requestId: string) =>
	hospitalRequest<PurgeResult>(`/residents/${encodeURIComponent(record.id)}/purge`, 'DELETE', {
		revision: record.revision,
		number: record.number,
		confirmed: true,
		request_id: requestId
	});
export const emptyRecycleBin = (snapshot: string, requestId: string) =>
	hospitalRequest<PurgeResult>('/recycle-bin/empty', 'POST', {
		snapshot,
		confirmation: '清空回收站',
		request_id: requestId
	});
export const recycleResident = (record: Resident, restore = false, reason = '') =>
	hospitalRequest<{ resident: Resident; already_processed: boolean }>(
		`/residents/${encodeURIComponent(record.id)}${restore ? '/restore' : ''}`,
		restore ? 'POST' : 'DELETE',
		{
			revision: record.revision,
			number: record.number,
			reason
		}
	);
export const readResident = (id: string) =>
	hospitalRequest<ResidentDetail>(`/residents/${encodeURIComponent(id)}`);
export const openOrCreateResident = (
	name: string,
	number: string,
	confirm_distinct: boolean,
	request_id?: string
) =>
	hospitalRequest<OpenResult>('/residents', 'POST', { name, number, confirm_distinct, request_id });
export const saveResidentSummary = (id: string, summary: string, revision: number) =>
	hospitalRequest<SavedSummary>(`/residents/${encodeURIComponent(id)}/summary`, 'PUT', {
		summary,
		revision
	});
export const saveResidentFeedback = (id: string, body: string) =>
	hospitalRequest<Feedback>(`/residents/${encodeURIComponent(id)}/feedback`, 'POST', { body });
