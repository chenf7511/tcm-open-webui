<script>
	export let show = false, size = 'xl', ariaLabel = '', containerClassName = '';
</script>
<svelte:window on:keydown={event => { if (event.key === 'Escape') show = false; }} />
{#if show}<div class="overlay"><div role="dialog" aria-modal="true" aria-label={ariaLabel}><slot /></div></div>{/if}
<style>.overlay{position:fixed;inset:0;background:#142a2366;display:grid;place-items:center;padding:1rem;z-index:100} [role=dialog]{width:min(70rem,100%);background:#fff;border-radius:1rem;max-height:94dvh;overflow:hidden}@media(max-width:640px){.overlay{padding:.5rem}}</style>
