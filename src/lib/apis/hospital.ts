import { WEBUI_API_BASE_URL } from '$lib/constants';

export type Resident = { id: string; number: string; name: string; chat_id: string };
export type Feedback = { id: string; body: string; author: string; created_at: number };
export type ResidentDetail = Resident & { summary: string; revision: number; feedback: Feedback[] };
type SavedSummary = Pick<ResidentDetail, 'summary' | 'revision'>;
type OpenResult = { created: boolean; resident?: Resident; candidates?: Resident[] };

export async function hospitalRequest<T>(path: string, method = 'GET', body?: unknown): Promise<T> {
	const response = await fetch(`${WEBUI_API_BASE_URL}/hospital${path}`, {
		method,
		cache: 'no-store',
		headers: {
			Authorization: `Bearer ${localStorage.token}`,
			...(body === undefined ? {} : { 'Content-Type': 'application/json' })
		},
		body: body === undefined ? undefined : JSON.stringify(body)
	});
	const result = await response.json();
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

export const searchResidents = (q = '') =>
	hospitalRequest<Resident[]>(`/residents?${new URLSearchParams({ q })}`);
export const readResident = (id: string) =>
	hospitalRequest<ResidentDetail>(`/residents/${encodeURIComponent(id)}`);
export const openOrCreateResident = (name: string, number: string, confirm_distinct: boolean) =>
	hospitalRequest<OpenResult>('/residents', 'POST', { name, number, confirm_distinct });
export const saveResidentSummary = (id: string, summary: string, revision: number) =>
	hospitalRequest<SavedSummary>(`/residents/${encodeURIComponent(id)}/summary`, 'PUT', {
		summary,
		revision
	});
export const saveResidentFeedback = (id: string, body: string) =>
	hospitalRequest<Feedback>(`/residents/${encodeURIComponent(id)}/feedback`, 'POST', { body });
