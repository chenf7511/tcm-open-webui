<script lang="ts">
	import { onDestroy } from 'svelte';
	export let onSession: (value: any) => Promise<void>;
	let mobile='',code='',busy=false,sending=false,error='',notice='',remaining=0;
	let timer: ReturnType<typeof setInterval>;
	onDestroy(()=>clearInterval(timer));
	async function request(path: string, value: any) {
		const response=await fetch('/api/v1/care-legacy-auth/'+path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(value)});
		const result=await response.json();
		if(!response.ok) throw new Error(typeof result.detail==='string'?result.detail:'认证未完成，请稍后重试');
		return result;
	}
	async function send() {
		if(sending || remaining || !/^1[3-9]\d{9}$/.test(mobile)) return;
		sending=true;error='';notice='';
		try {
			const result=await request('code',{mobile});
			notice='验证码已发送至 '+(result.masked_mobile ?? '原账号绑定的手机号');remaining=60;
			clearInterval(timer);timer=setInterval(()=>{remaining=Math.max(0,remaining-1);if(!remaining)clearInterval(timer);},1000);
		} catch(e) {error=e instanceof Error?e.message:'验证码发送未完成';}
		finally {sending=false;}
	}
	async function login() {
		busy=true;error='';
		try {await onSession(await request('verify',{mobile,code}));code='';}
		catch(e) {error=e instanceof Error?e.message:'登录未完成';}
		finally {busy=false;}
	}
</script>

<form class="legacy-login" on:submit|preventDefault={login}>
	<h2>岐元笔记原账号登录</h2><p>使用已审核专业账号的绑定手机号，无需重新注册。</p>
	<label for="legacy-mobile">手机号<input id="legacy-mobile" bind:value={mobile} type="tel" inputmode="tel" autocomplete="tel" maxlength="11" required pattern={'1[3-9][0-9]{9}'} placeholder="原账号绑定的手机号" /></label>
	<label for="legacy-code">验证码<div class="code"><input id="legacy-code" bind:value={code} inputmode="numeric" autocomplete="one-time-code" required maxlength="8" placeholder="输入短信验证码" /><button type="button" disabled={sending || remaining>0 || !/^1[3-9]\d{9}$/.test(mobile)} on:click={send}>{remaining?`${remaining} 秒后重发`:sending?'正在发送…':'获取验证码'}</button></div></label>
	{#if notice}<p role="status">{notice}</p>{/if}{#if error}<p class="error" role="alert">{error}</p>{/if}
	<button class="primary" type="submit" disabled={busy}>{busy?'正在登录…':'手机号登录'}</button>
</form>

<style>
	.legacy-login{border:1px solid #dce7df;border-radius:1rem;padding:1.2rem;margin-bottom:1.4rem;color:#294536}h2{font-size:1.2rem;font-weight:600}p{font-size:.8rem;color:#74867a;line-height:1.6;margin:.5rem 0}label{font-size:.85rem;display:block;margin-top:.8rem}input{display:block;border:1px solid #d1dfd5;border-radius:.65rem;padding:.7rem;width:100%;background:transparent;margin-top:.35rem}.code{display:flex;gap:.5rem;align-items:center}.code input{min-width:0}.code button{white-space:nowrap;font-size:.8rem;color:#245e4c}.primary{width:100%;margin-top:1rem;background:#245e4c;color:white;border-radius:.65rem;padding:.65rem}button:disabled{opacity:.45}.error{color:#a24b3d}
</style>
