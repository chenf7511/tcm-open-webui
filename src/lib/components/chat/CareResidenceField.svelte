<script lang="ts">
	import { createEventDispatcher } from 'svelte';
	import catalogue from '$lib/assets/care-administrative-divisions.json';

	// Same snapshot and cascade rules as Qiyuan's StructuredResidenceFields.
	// Keep the existing intake string contract; never rewrite legacy addresses on load.
	type County = { code: string; name: string };
	type City = County & { counties: County[] };
	type Province = County & { cities: City[]; direct_counties: County[] };
	const provinces: Province[] = catalogue.provinces;
	const DIRECT = '__direct_counties__';
	const OVERSEAS = '__overseas__';
	const UNAVAILABLE = '__code_unavailable__:';
	export let id: string;
	export let value = '';
	const dispatch = createEventDispatcher<{ change: string }>();
	let provinceCode = '';
	let cityCode = '';
	let countyCode = '';
	let lastValue: string | undefined;
	let legacy = false;
	$: if (value !== lastValue) {
		restore(value);
		lastValue = value;
	}
	$: province = provinces.find((item) => item.code === provinceCode);
	const citiesFor = (item?: Province): City[] =>
		item
			? [
					...item.cities,
					...(item.direct_counties.length
						? [{ code: DIRECT, name: '省直辖县级行政区', counties: item.direct_counties }]
						: [])
				]
			: [];
	$: cities = citiesFor(province);
	$: city = cities.find((item) => item.code === cityCode);
	$: counties = city?.counties ?? [];

	function restore(text: string) {
		provinceCode = cityCode = countyCode = '';
		legacy = false;
		if (!text) return;
		if (text === '境外') {
			provinceCode = OVERSEAS;
			return;
		}
		if (catalogue.metadata.code_unavailable_regions.some((item) => item.name === text)) {
			provinceCode = UNAVAILABLE + text;
			return;
		}
		const parts = text.split('/');
		const p = provinces.find((item) => item.name === parts[0]);
		if (p) {
			const options = citiesFor(p);
			const municipality =
				p.cities.length === 1 && p.cities[0].code === p.code ? p.cities[0] : undefined;
			const directOnly = !p.cities.length
				? options.find((item) => item.code === DIRECT)
				: undefined;
			const normal = p.cities.find((item) => item.name === parts[1]);
			const direct = p.direct_counties.some((item) => item.name === parts[1])
				? options.find((item) => item.code === DIRECT)
				: undefined;
			const c = municipality ?? normal ?? direct ?? (parts.length === 1 ? directOnly : undefined);
			const countyName = c && c.code !== p.code && c.code !== DIRECT ? parts[2] : parts[1];
			const county = c?.counties.find((item) => item.name === countyName);
			const expected = [
				p.name,
				c && c.code !== p.code && c.code !== DIRECT ? c.name : '',
				county?.name
			]
				.filter(Boolean)
				.join('/');
			if (expected === text) {
				provinceCode = p.code;
				cityCode = c?.code ?? '';
				countyCode = county?.code ?? '';
				return;
			}
		}
		legacy = true;
	}

	function emit(p?: Province, c?: City, county = '') {
		const next = [
			p?.name,
			c && c.code !== p?.code && c.code !== DIRECT ? c.name : '',
			c?.counties.find((item) => item.code === county)?.name
		]
			.filter(Boolean)
			.join('/');
		lastValue = next;
		legacy = false;
		dispatch('change', next);
	}

	function chooseProvince(code: string) {
		provinceCode = code;
		cityCode = countyCode = '';
		if (code === OVERSEAS || code.startsWith(UNAVAILABLE)) {
			const next = code === OVERSEAS ? '境外' : code.slice(UNAVAILABLE.length);
			lastValue = next;
			legacy = false;
			dispatch('change', next);
			return;
		}
		const p = provinces.find((item) => item.code === code);
		const automatic =
			p?.cities.length === 1 && p.cities[0].code === p.code
				? p.cities[0]
				: p && !p.cities.length
					? citiesFor(p).find((item) => item.code === DIRECT)
					: undefined;
		cityCode = automatic?.code ?? '';
		emit(p, automatic);
	}

	function chooseCity(code: string) {
		cityCode = code;
		countyCode = '';
		emit(
			province,
			cities.find((item) => item.code === code)
		);
	}
</script>

{#if legacy}<p class="legacy">历史地址待核验：{value}。原记录保留，请从下方选择标准省市区。</p>{/if}
<div class="residence-selects">
	<label
		>省／直辖市<select
			{id}
			aria-label="常居地省／直辖市"
			value={provinceCode}
			on:change={(event) => chooseProvince(event.currentTarget.value)}
		>
			<option value="">请选择</option>
			{#each provinces as item}<option value={item.code}>{item.name}</option>{/each}
			{#each catalogue.metadata.code_unavailable_regions as item}<option
					value={UNAVAILABLE + item.name}>{item.name}（{item.reason}）</option
				>{/each}
			<option value={OVERSEAS}>境外（国内行政区划不适用）</option>
		</select></label
	>
	<label
		>市<select
			aria-label="常居地市"
			value={cityCode}
			disabled={!province || !cities.length}
			on:change={(event) => chooseCity(event.currentTarget.value)}
		>
			<option value="">{province && !cities.length ? '该层级不适用' : '请选择'}</option>
			{#each cities as item}<option value={item.code}>{item.name}</option>{/each}
		</select></label
	>
	<label
		>区／县<select
			aria-label="常居地区／县"
			value={countyCode}
			disabled={!city || !counties.length}
			on:change={(event) => {
				countyCode = event.currentTarget.value;
				emit(province, city, countyCode);
			}}
		>
			<option value="">{city && !counties.length ? '该层级不适用' : '请选择'}</option>
			{#each counties as item}<option value={item.code}>{item.name}</option>{/each}
		</select></label
	>
</div>

<style>
	.residence-selects {
		display: grid;
		grid-template-columns: repeat(3, minmax(0, 1fr));
		gap: 0.5rem;
	}
	label {
		min-width: 0;
		font-size: 0.78rem;
		color: #52675b;
	}
	select {
		display: block;
		width: 100%;
		min-width: 0;
		margin-top: 0.25rem;
		border: 1px solid #cbdad2;
		border-radius: 0.5rem;
		padding: 0.55rem 0.35rem;
		font: inherit;
		font-size: 0.85rem;
		background: #fff;
		color: #243b31;
	}
	select:disabled {
		opacity: 0.55;
	}
	.legacy {
		margin-bottom: 0.5rem;
		color: #7a6040;
		font-size: 0.8rem;
		overflow-wrap: anywhere;
	}
	:global(.dark) label {
		color: #c3d5ca;
	}
	:global(.dark) select {
		background: #293730;
		color: #e4eee8;
		border-color: #52685b;
	}
	@media (max-width: 600px) {
		.residence-selects {
			grid-template-columns: 1fr;
		}
	}
</style>
