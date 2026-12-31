import { WEBUI_API_BASE_URL } from '$lib/constants';

export async function platformRequest(path: string, method = 'GET', body?: unknown): Promise<any> {
	const response = await fetch(`${WEBUI_API_BASE_URL}/care-platform${path}`, {
		method, cache: 'no-store', headers: { Authorization: `Bearer ${localStorage.token}`,
			...(body === undefined ? {} : { 'Content-Type': 'application/json' }) },
		body: body === undefined ? undefined : JSON.stringify(body)
	});
	let result: any;
	try {
		result = await response.json();
	} catch {
		throw new Error('服务暂时无法返回完整数据，请稍后重试。');
	}
	if (!response.ok) {
		throw new Error(typeof result?.detail === 'string' ? result.detail : '请检查填写内容');
	}
	return result;
}
