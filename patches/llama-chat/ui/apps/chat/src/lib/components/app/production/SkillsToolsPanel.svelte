<script lang="ts">
	import { Button } from '@ggml-org/llama-ui/ui/button';
	import {
		invokeProductionTool,
		isProductionSkillId
	} from '#lib/services/production-agent.service.ts';
	import { agentSessionsStore, conversationsStore, uiStore } from '#lib/stores/index.ts';
	import { onMount } from 'svelte';

	interface SkillItem {
		id: string;
		title: string;
		preview: string;
		path?: string;
	}
	interface ToolParam {
		name: string;
		required: boolean;
		default: unknown;
	}
	interface ToolItem {
		name: string;
		doc: string;
		params?: ToolParam[];
	}

	let { tab = $bindable<'skills' | 'tools'>('skills') }: { tab?: 'skills' | 'tools' } = $props();

	let apiKey = $state('');
	let query = $state('');
	let skills = $state<SkillItem[]>([]);
	let tools = $state<ToolItem[]>([]);
	let error = $state('');
	let loading = $state(false);

	let selectedTool = $state('');
	let toolHours = $state(24);
	let toolStationId = $state('');
	let toolBusy = $state(false);
	let toolResult = $state('');
	let toolError = $state('');

	onMount(() => {
		apiKey = sessionStorage.getItem('apikey') || sessionStorage.getItem('agent-api-key') || '';
		void load();
	});

	async function load() {
		loading = true;
		error = '';
		try {
			sessionStorage.setItem('apikey', apiKey);
			const r = await fetch('/api/v1/skills', {
				headers: { 'X-API-Key': apiKey }
			});
			if (!r.ok) throw new Error(`${r.status} ${r.statusText}`);
			const data = await r.json();
			skills = data.skills || [];
			tools = data.tools || [];
		} catch (e) {
			error = e instanceof Error ? e.message : String(e);
			skills = [];
			tools = [];
		} finally {
			loading = false;
		}
	}

	function matches(hay: string): boolean {
		const q = query.trim().toLowerCase();
		return !q || hay.toLowerCase().includes(q);
	}

	let filteredSkills = $derived(
		skills.filter((s) => matches(`${s.id} ${s.title} ${s.preview}`))
	);
	let filteredTools = $derived(tools.filter((t) => matches(`${t.name} ${t.doc}`)));

	function selectSkill(s: SkillItem) {
		if (!isProductionSkillId(s.id)) {
			error = `Skill "${s.id}" is not a runnable task_type.`;
			return;
		}
		uiStore.selectSkill(s.id, s.title || s.id);
		const conv = conversationsStore.activeConversation;
		if (conv) {
			agentSessionsStore.markConversationAsAgent(conv.id, s.id, s.title || s.id);
		}
	}

	async function runToolTest() {
		if (!selectedTool.trim()) return;
		toolBusy = true;
		toolError = '';
		toolResult = '';
		const out = await invokeProductionTool({
			tool: selectedTool,
			hours: toolHours,
			stationId: toolStationId.trim() || null
		});
		toolBusy = false;
		if (!out.ok) {
			toolError = out.error;
			return;
		}
		toolResult = JSON.stringify(out.result, null, 2);
	}
</script>

<div class="flex h-full min-h-0 flex-col gap-3 overflow-hidden p-3 text-sm">
	<p class="text-xs text-muted-foreground">
		Select a <b>Skill</b> to arm a Production AI Agent — the next chat message runs that workflow.
		Use <b>Tools</b> to call FastAPI tool endpoints directly for testing.
	</p>

	{#if uiStore.selectedSkillId}
		<div
			class="flex items-center gap-2 rounded-md border border-border bg-muted/40 px-2 py-1.5 text-xs"
		>
			<span class="min-w-0 flex-1 truncate">
				Active agent skill: <b>{uiStore.selectedSkillTitle || uiStore.selectedSkillId}</b>
			</span>
			<label class="flex items-center gap-1 text-muted-foreground">
				hours
				<input
					class="w-14 rounded border border-border bg-background px-1 py-0.5"
					type="number"
					min="1"
					max="744"
					bind:value={uiStore.analysisHours}
				/>
			</label>
			<Button size="sm" variant="ghost" onclick={() => uiStore.clearSelectedSkill()}>Clear</Button>
		</div>
	{/if}

	<label class="grid gap-1 text-xs">
		<span class="text-muted-foreground">API key (AGENT_API_KEY)</span>
		<input
			class="rounded-md border border-border bg-background px-2 py-1.5"
			type="password"
			bind:value={apiKey}
			onchange={() => void load()}
			placeholder="Paste X-API-Key"
		/>
	</label>

	<label class="grid gap-1 text-xs">
		<span class="text-muted-foreground">Filter skills & tools</span>
		<input
			class="rounded-md border border-border bg-background px-2 py-1.5"
			type="search"
			bind:value={query}
			placeholder="Filter by name or text…"
		/>
	</label>

	<div class="flex gap-1">
		<Button
			size="sm"
			variant={tab === 'skills' ? 'secondary' : 'ghost'}
			onclick={() => (tab = 'skills')}
		>
			Skills ({filteredSkills.length})
		</Button>
		<Button
			size="sm"
			variant={tab === 'tools' ? 'secondary' : 'ghost'}
			onclick={() => (tab = 'tools')}
		>
			Tools ({filteredTools.length})
		</Button>
		<Button size="sm" variant="ghost" onclick={() => void load()} disabled={loading}>
			Refresh
		</Button>
	</div>

	{#if error}
		<div class="rounded-md border border-border bg-muted/40 p-2 text-xs text-destructive">
			{error}. Paste AGENT_API_KEY from <code>.env</code>, then Refresh.
		</div>
	{/if}

	<div class="min-h-0 flex-1 space-y-2 overflow-auto">
		{#if loading}
			<div class="text-muted-foreground">Loading…</div>
		{:else if tab === 'skills'}
			{#each filteredSkills as s (s.id)}
				<button
					type="button"
					class="w-full rounded-lg border p-3 text-left transition-colors hover:bg-muted/40 {uiStore.selectedSkillId ===
					s.id
						? 'border-primary bg-muted/50'
						: 'border-border bg-card'}"
					onclick={() => selectSkill(s)}
				>
					<h3 class="font-medium">
						{s.id}{#if s.title}
							— {s.title}{/if}
					</h3>
					<p class="mt-1 text-[11px] text-muted-foreground">
						Click to select · marks this as an agent · next message runs the skill
					</p>
					<pre
						class="mt-2 max-h-40 overflow-auto whitespace-pre-wrap rounded-md bg-muted/40 p-2 text-xs">{s.preview}</pre>
				</button>
			{:else}
				<div class="text-muted-foreground">No skills match.</div>
			{/each}
		{:else}
			<p class="text-xs text-muted-foreground">
				Test production tools via <code>POST /api/v1/tools/invoke</code>. Skills still choose tools
				automatically when an agent runs.
			</p>

			<div class="grid gap-2 rounded-lg border border-border bg-muted/20 p-3 text-xs">
				<label class="grid gap-1">
					<span class="text-muted-foreground">Tool</span>
					<select
						class="rounded-md border border-border bg-background px-2 py-1.5"
						bind:value={selectedTool}
					>
						<option value="">Select a tool…</option>
						{#each filteredTools as t (t.name)}
							<option value={t.name}>{t.name}</option>
						{/each}
					</select>
				</label>
				<div class="flex flex-wrap gap-2">
					<label class="grid gap-1">
						<span class="text-muted-foreground">Hours</span>
						<input
							class="w-20 rounded-md border border-border bg-background px-2 py-1.5"
							type="number"
							min="1"
							max="744"
							bind:value={toolHours}
						/>
					</label>
					<label class="grid min-w-[8rem] flex-1 gap-1">
						<span class="text-muted-foreground">Station ID (optional)</span>
						<input
							class="rounded-md border border-border bg-background px-2 py-1.5"
							type="text"
							bind:value={toolStationId}
							placeholder="e.g. ST-01"
						/>
					</label>
				</div>
				<Button
					size="sm"
					disabled={!selectedTool.trim() || toolBusy}
					onclick={() => void runToolTest()}
				>
					{toolBusy ? 'Invoking…' : 'Test via FastAPI'}
				</Button>
				{#if toolError}
					<div class="text-destructive">{toolError}</div>
				{/if}
				{#if toolResult}
					<pre
						class="max-h-48 overflow-auto whitespace-pre-wrap rounded-md bg-background p-2 font-mono text-[11px]">{toolResult}</pre>
				{/if}
			</div>

			{#each filteredTools as t (t.name)}
				<button
					type="button"
					class="w-full rounded-lg border p-3 text-left transition-colors hover:bg-muted/40 {selectedTool ===
					t.name
						? 'border-primary bg-muted/50'
						: 'border-border bg-card'}"
					onclick={() => (selectedTool = t.name)}
				>
					<h3 class="font-medium">{t.name}</h3>
					<p class="mt-1 text-xs text-muted-foreground">{t.doc || '(no docstring)'}</p>
					{#if t.params?.length}
						<p class="mt-1 text-[11px] text-muted-foreground">
							params: {t.params.map((p) => p.name).join(', ')}
						</p>
					{/if}
				</button>
			{:else}
				<div class="text-muted-foreground">No tools match.</div>
			{/each}
		{/if}
	</div>
</div>
