<script lang="ts">
	import { toast } from 'svelte-sonner';

	import { page } from '$app/stores';
	import { goto } from '$app/navigation';
	import { onMount } from 'svelte';
	import { config } from '$lib/stores';

	$: error = $page.url.searchParams.get('error');
	$: if (error) toast.error(error);

	onMount(() => {
		if ($config?.features?.enable_hospital_workspace && !sessionStorage.hospitalHomeVisited) {
			sessionStorage.hospitalHomeVisited = '1';
			if (!$page.url.searchParams.has('general')) void goto('/care', { replaceState: true });
		}
	});
</script>
