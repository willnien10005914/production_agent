<script lang="ts">
	import { Button } from '@ggml-org/llama-ui/ui/button';
	import { uiStore } from '#lib/stores/index.ts';
	import { browser } from '$app/env';
	import Bot from '@lucide/svelte/icons/bot';
	import LayoutDashboard from '@lucide/svelte/icons/layout-dashboard';
	import ListTree from '@lucide/svelte/icons/list-tree';
	import Wrench from '@lucide/svelte/icons/wrench';
	import X from '@lucide/svelte/icons/x';
	import SkillsToolsPanel from './SkillsToolsPanel.svelte';

	/** Always same host/port as the page (never hardcode localhost). */
	let dashboardSrc = $derived(
		browser ? `${window.location.origin}/production/?embed=1` : '/production/?embed=1'
	);

	let skillsTab = $state<'skills' | 'tools'>('skills');

	$effect(() => {
		if (uiStore.productionPanelTab === 'tools') skillsTab = 'tools';
		if (uiStore.productionPanelTab === 'skills') skillsTab = 'skills';
	});
</script>

<aside
	class="flex h-dvh w-full max-w-[min(42rem,100vw)] shrink-0 flex-col border-l border-border bg-background md:sticky md:top-0 md:h-dvh"
	aria-label="New agent panel"
>
	<header class="flex items-center gap-2 border-b border-border px-3 py-2">
		<Bot class="size-4 text-muted-foreground" />
		<div class="min-w-0 flex-1">
			<div class="truncate text-sm font-medium">New agent</div>
			<div class="truncate text-xs text-muted-foreground">
				Production AI Agent · create or use skills & tools
			</div>
		</div>
		<Button
			variant="ghost"
			size="icon"
			class="size-8"
			onclick={() => uiStore.closeProductionPanel()}
			aria-label="Close new agent panel"
		>
			<X class="size-4" />
		</Button>
	</header>

	<div class="flex flex-wrap gap-1 border-b border-border px-2 py-1.5">
		<Button
			variant={uiStore.productionPanelTab === 'skills' || uiStore.productionPanelTab === 'tools'
				? uiStore.productionPanelTab === 'skills'
					? 'secondary'
					: 'ghost'
				: 'ghost'}
			size="sm"
			class="gap-1.5"
			onclick={() => {
				uiStore.productionPanelTab = 'skills';
				skillsTab = 'skills';
			}}
		>
			<ListTree class="size-3.5" />
			Skills
		</Button>
		<Button
			variant={uiStore.productionPanelTab === 'tools' ? 'secondary' : 'ghost'}
			size="sm"
			class="gap-1.5"
			onclick={() => {
				uiStore.productionPanelTab = 'tools';
				skillsTab = 'tools';
			}}
		>
			<Wrench class="size-3.5" />
			Tools
		</Button>
		<Button
			variant={uiStore.productionPanelTab === 'dashboard' ? 'secondary' : 'ghost'}
			size="sm"
			class="gap-1.5"
			onclick={() => (uiStore.productionPanelTab = 'dashboard')}
		>
			<LayoutDashboard class="size-3.5" />
			Dashboard
		</Button>
	</div>

	{#if uiStore.productionPanelTab === 'dashboard'}
		<iframe
			title="Production dashboard"
			class="min-h-0 w-full flex-1 border-0 bg-background"
			src={dashboardSrc}
		></iframe>
	{:else}
		<div class="min-h-0 flex-1 overflow-hidden">
			<SkillsToolsPanel bind:tab={skillsTab} />
		</div>
	{/if}
</aside>
