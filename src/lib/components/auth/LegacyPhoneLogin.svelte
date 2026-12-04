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
	$: validMobile = /^1[3-9]\d{9}$/.test(mobile);
	onDestroy(() => clearInterval(timer));
	async function request(path: string, value: Record<string, string>) {
		const response = await fetch('/api/v1/care-legacy-auth/' + path, {
			method: 'POST',
			headers: { 'Content-Type': 'application/json' },
			body: JSON.stringify(value)
		});
		const result = await response.json();
		if (!response.ok)
			throw new Error(typeof result.detail === 'string' ? result.detail : '认证未完成，请稍后重试');
		return result;
	}
	async function send() {
		if (sending || busy || remaining || !validMobile) return;
		sending = true;
		error = '';
		notice = '';
		try {
			const result = await request('code', { mobile });
			notice = '验证码已发送至 ' + (result.masked_mobile ?? '账号绑定的手机号');
			remaining = 60;
			clearInterval(timer);
			timer = setInterval(() => {
				remaining = Math.max(0, remaining - 1);
				if (!remaining) clearInterval(timer);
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
			await onSession(await request('verify', { mobile, code }));
			code = '';
		} catch (value) {
			error = value instanceof Error ? value.message : '登录未完成';
		} finally {
			busy = false;
		}
	}
</script>

<div class="phone-login">
	<header>
		<img src="/brand/qiyuan.svg" alt="" />
		<h1>登录{APP_NAME}</h1>
		<p>使用岐元笔记账号，无需重新注册</p>
	</header>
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
	#legacy-mobile {
		margin-bottom: 1.25rem;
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
	:global(.dark) .send-code:hover:not(:disabled) {
		background: #293b32;
	}
</style>
