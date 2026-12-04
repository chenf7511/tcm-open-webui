import { WEBUI_API_BASE_URL } from '$lib/constants';

export async function platformRequest(path: string, method = 'GET', body?: unknown): Promise<any> {
	const response = await fetch(`${WEBUI_API_BASE_URL}/care-platform${path}`, {
		method, cache: 'no-store', headers: { Authorization: `Bearer ${localStorage.token}`,
			...(body === undefined ? {} : { 'Content-Type': 'application/json' }) },
		body: body === undefined ? undefined : JSON.stringify(body)
	});
	const result = await response.json();
	if (!response.ok) throw new Error(typeof result.detail === 'string' ? result.detail : '请检查填写内容');
	return result;
}
