<script lang="ts">
	import { onDestroy } from 'svelte';
	import { APP_NAME } from '$lib/constants';
	export let onSession: (value: any) => Promise<void>;
	let mobile = '',
		code = '',
		busy = false,
		sending = false,
		error = '',
		notice = '',
		remaining = 0;
	let timer: ReturnType<typeof setInterval>;
	let cooldownUntilByMobile: Record<string, number> = {};
	let nowSeconds = Math.floor(Date.now() / 1000);
	let stage = 'login', verificationToken = '';
	let application = { name: '', organization: '', department: '' };
	$: validMobile = /^1[3-9]\d{9}$/.test(mobile);
	$: remaining = Math.max(0, (cooldownUntilByMobile[mobile] ?? 0) - nowSeconds);
	onDestroy(() => clearInterval(timer));
	async function request(path: string, value: Record<string, string>) {
		const response = await fetch('/api/v1/care-phone-auth/' + path, {
			method: 'POST',
			headers: { 'Content-Type': 'application/json' },
			body: JSON.stringify(value)
		});
		let result: any = {};
		try {
			result = await response.json();
		} catch {
			throw new Error('认证服务响应异常，请稍后重试');
		}
		if (!response.ok)
			throw new Error(typeof result.detail === 'string' ? result.detail : '认证未完成，请稍后重试');
		return result;
	}
	async function send() {
		if (sending || busy || remaining || !validMobile) return;
		const targetMobile = mobile;
		sending = true;
		error = '';
		notice = '';
		try {
			const result = await request('code', { mobile: targetMobile });
			notice = '验证码已发送至 ' + (result.masked_mobile ?? '账号绑定的手机号');
			nowSeconds = Math.floor(Date.now() / 1000);
			cooldownUntilByMobile = { ...cooldownUntilByMobile, [targetMobile]: nowSeconds + 60 };
			clearInterval(timer);
			timer = setInterval(() => {
				nowSeconds = Math.floor(Date.now() / 1000);
				if (!Object.values(cooldownUntilByMobile).some((until) => until > nowSeconds)) {
					clearInterval(timer);
				}
			}, 1000);
		} catch (value) {
			error = value instanceof Error ? value.message : '验证码发送未完成';
		} finally {
			sending = false;
		}
	}
	async function login() {
		if (busy || sending) return;
		if (!validMobile || !/^\d{4,8}$/.test(code)) {
			error = '请填写正确的手机号和短信验证码。';
			return;
		}
		busy = true;
		error = '';
		try {
			const result = await request('continue', { mobile, code });
			if (result.status === 'application_required' || result.status === 'application_pending') {
				application = { name: result.application_name ?? '', organization: result.application_organization ?? '', department: result.application_department ?? '' };
				verificationToken = result.verification_token ?? '';
				stage = result.status === 'application_required' ? 'application' : 'pending';
				notice = result.application_reason ?? '';
			} else await onSession(result);
			code = '';
		} catch (value) {
			error = value instanceof Error ? value.message : '登录未完成';
		} finally {
			busy = false;
		}
	}
	async function apply() {
		busy = true; error = '';
		try { await request('application', { mobile, verification_token: verificationToken, ...application }); stage = 'pending'; verificationToken = ''; notice = ''; }
		catch (value) { error = value instanceof Error ? value.message : '申请未完成'; }
		finally { busy = false; }
	}
	function restart() { stage = 'login'; verificationToken = ''; code = ''; error = ''; notice = ''; }
</script>

<div class="phone-login">
	<header>
		<img src="/brand/qiyuan.svg" alt="" />
		<h1>登录{APP_NAME}</h1>
		<p>原账号继续使用原手机号，新用户验证后可申请专业账号</p>
	</header>
	{#if stage === 'application'}
		<form on:submit|preventDefault={apply}>
			<p class="stage-lead">手机号已验证，请填写专业资料，由管理员审核并分配机构。</p>
			<label for="phone-application-name">姓名</label><input class="field-input" id="phone-application-name" bind:value={application.name} required maxlength="80" disabled={busy} />
			<label for="phone-application-organization">所属机构</label><input class="field-input" id="phone-application-organization" bind:value={application.organization} required maxlength="160" disabled={busy} />
			<label for="phone-application-department">科室或岗位</label><input id="phone-application-department" bind:value={application.department} required maxlength="80" disabled={busy} />
			{#if notice}<p class="notice" role="status">{notice}</p>{/if}{#if error}<p role="alert" class="error">{error}</p>{/if}
			<button class="primary" type="submit" disabled={busy}>{busy ? '正在提交…' : '提交专业账号申请'}</button><button class="secondary" type="button" disabled={busy} on:click={restart}>返回手机号登录</button>
		</form>
	{:else if stage === 'pending'}
		<section class="pending-card"><h2>申请待审核</h2><p>{application.name}，您的专业账号申请已提交。审核通过并分配机构后，使用原手机号和验证码登录。</p><button class="secondary" type="button" on:click={restart}>返回手机号登录</button></section>
	{:else}
	<form on:submit|preventDefault={login}>
		<label for="legacy-mobile">手机号</label>
		<input
			id="legacy-mobile"
			bind:value={mobile}
			type="tel"
			inputmode="tel"
			autocomplete="tel"
			maxlength="11"
			required
			pattern={'1[3-9][0-9]{9}'}
			placeholder="请输入账号绑定的手机号"
			disabled={busy || sending}
		/>
		<label for="legacy-code">验证码</label>
		<div class="code-row">
			<input
				id="legacy-code"
				bind:value={code}
				inputmode="numeric"
				autocomplete="one-time-code"
				required
				maxlength="8"
				pattern={'[0-9]{4,8}'}
				placeholder="请输入短信验证码"
				disabled={busy}
			/>
			<button
				class="send-code"
				type="button"
				disabled={sending || busy || remaining > 0 || !validMobile}
				on:click={send}
				>{remaining ? `${remaining} 秒后重发` : sending ? '正在发送…' : '获取验证码'}</button
			>
		</div>
		{#if notice}<p class="notice" role="status">{notice}</p>{/if}
		{#if error}<p class="error" role="alert">{error}</p>{/if}
		<button class="primary" type="submit" disabled={busy || sending}
			>{busy ? '正在登录…' : '登录'}</button
		>
	</form>
	{/if}
</div>

<style>
	.phone-login {
		--auth-ink: #162a22;
		--auth-muted: #5a6a61;
		--auth-line: #dce7df;
		--auth-surface: #fff;
		color: var(--auth-ink);
	}
	header {
		text-align: center;
		margin-bottom: 2rem;
	}
	header img {
		width: 2.75rem;
		height: 2.75rem;
		border-radius: 0.75rem;
		margin: 0 auto 1.25rem;
	}
	h1 {
		font-size: 1.4rem;
		font-weight: 650;
		line-height: 1.4;
		letter-spacing: -0.02em;
	}
	header p {
		margin-top: 0.625rem;
		color: var(--auth-muted);
		font-size: 0.85rem;
	}
	form {
		display: flex;
		flex-direction: column;
	}
	label {
		display: block;
		margin-bottom: 0.5rem;
		font-size: 0.85rem;
		font-weight: 500;
		text-align: left;
	}
	input {
		display: block;
		min-width: 0;
		width: 100%;
		height: 3rem;
		border: 1px solid var(--auth-line);
		border-radius: 0.65rem;
		padding: 0 0.875rem;
		background: var(--auth-surface);
		color: var(--auth-ink);
		font-size: 0.9rem;
		text-align: left;
	}
	input::placeholder {
		color: var(--auth-muted);
		opacity: 0.75;
	}
	#legacy-mobile,
	.field-input {
		margin-bottom: 1.25rem;
	}
	.stage-lead {
		margin-bottom: 1.25rem;
		color: var(--auth-muted);
		font-size: 0.86rem;
		line-height: 1.6;
		text-align: left;
	}
	.pending-card {
		text-align: left;
		border: 1px solid var(--auth-line);
		border-radius: 0.85rem;
		padding: 1.25rem;
		background: var(--auth-surface);
	}
	.pending-card h2 {
		font-size: 1.12rem;
		font-weight: 650;
		margin-bottom: 0.65rem;
	}
	.pending-card p {
		font-size: 0.88rem;
		line-height: 1.65;
		color: var(--auth-muted);
	}
	.code-row {
		display: flex;
		align-items: center;
		gap: 0.625rem;
	}
	.code-row input {
		flex: 1;
	}
	.send-code {
		flex: none;
		height: 3rem;
		min-width: 6.75rem;
		padding: 0 0.75rem;
		border: 1px solid var(--auth-line);
		border-radius: 0.65rem;
		background: var(--auth-surface);
		color: #235d49;
		font-size: 0.82rem;
		white-space: nowrap;
	}
	.send-code:hover:not(:disabled) {
		background: #f2f7f3;
	}
	.primary {
		width: 100%;
		margin-top: 1.5rem;
		min-height: 3rem;
		padding: 0.625rem 1rem;
		background: #235d49;
		color: white;
		border-radius: 0.65rem;
		font-weight: 600;
		font-size: 0.95rem;
	}
	.primary:hover:not(:disabled) {
		background: #194735;
	}
	.secondary {
		width: 100%;
		margin-top: 0.75rem;
		min-height: 2.85rem;
		padding: 0.55rem 1rem;
		border: 1px solid var(--auth-line);
		background: var(--auth-surface);
		color: var(--auth-ink);
		border-radius: 0.65rem;
		font-weight: 500;
		font-size: 0.9rem;
	}
	.secondary:hover:not(:disabled) {
		background: #f2f7f3;
	}
	button:disabled {
		opacity: 0.5;
		cursor: default;
	}
	input:focus-visible,
	button:focus-visible {
		outline: 2px solid #398361;
		outline-offset: 2px;
	}
	.notice,
	.error {
		margin: 0.75rem 0 0;
		font-size: 0.8rem;
		line-height: 1.5;
		overflow-wrap: anywhere;
		text-align: left;
	}
	.notice {
		color: var(--auth-muted);
	}
	.error {
		color: #a24035;
	}
	:global(.dark) .phone-login {
		--auth-ink: #e7f1eb;
		--auth-muted: #a7bbb0;
		--auth-line: #34433b;
		--auth-surface: #191f1c;
	}
	:global(.dark) .send-code {
		color: #8fd5b3;
	}
	:global(.dark) .send-code:hover:not(:disabled),
	:global(.dark) .secondary:hover:not(:disabled) {
		background: #293b32;
	}
</style>
