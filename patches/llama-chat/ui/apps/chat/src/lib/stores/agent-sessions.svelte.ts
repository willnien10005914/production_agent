/**
 * Tracks Production AI Agent sessions (skill runs) separately from plain chat.
 * Persists lightweight metadata in localStorage so the sidebar can show Chat vs Agent.
 */

export type AgentStatus = 'pending' | 'running' | 'completed' | 'failed' | 'cancelled';

export interface AgentSession {
	id: string;
	conversationId: string;
	skillId: string;
	skillTitle: string;
	status: AgentStatus;
	startedAt: number;
	finishedAt?: number;
	requestText?: string;
	error?: string;
}

const META_KEY = 'production-agent-conversations';
const SESSIONS_KEY = 'production-agent-sessions';

function loadJson<T>(key: string, fallback: T): T {
	if (typeof localStorage === 'undefined') return fallback;
	try {
		const raw = localStorage.getItem(key);
		return raw ? (JSON.parse(raw) as T) : fallback;
	} catch {
		return fallback;
	}
}

function saveJson(key: string, value: unknown) {
	if (typeof localStorage === 'undefined') return;
	localStorage.setItem(key, JSON.stringify(value));
}

function uid(prefix: string) {
	return `${prefix}-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
}

class AgentSessionsStore {
	/** conversationId → agent metadata for history badges */
	agentConversations = $state<Record<string, { skillId: string; skillTitle: string }>>(
		loadJson(META_KEY, {})
	);

	sessions = $state<AgentSession[]>([]);

	/** AbortControllers are runtime-only (not persisted). */
	#aborts = new Map<string, AbortController>();

	constructor() {
		// Orphaned pending/running from a prior page load cannot be resumed.
		const loaded = loadJson<AgentSession[]>(SESSIONS_KEY, []).map((s) =>
			s.status === 'pending' || s.status === 'running'
				? { ...s, status: 'cancelled' as AgentStatus, finishedAt: s.finishedAt ?? Date.now() }
				: s
		);
		this.sessions = loaded;
		saveJson(SESSIONS_KEY, loaded);
	}

	aliveCount = $derived(
		this.sessions.filter((s) => s.status === 'pending' || s.status === 'running').length
	);

	aliveSessions = $derived(
		this.sessions.filter((s) => s.status === 'pending' || s.status === 'running')
	);

	isAgentConversation(conversationId: string): boolean {
		return Boolean(this.agentConversations[conversationId]);
	}

	getConversationKind(conversationId: string): 'agent' | 'chat' {
		return this.isAgentConversation(conversationId) ? 'agent' : 'chat';
	}

	getStatusForConversation(conversationId: string): AgentStatus | null {
		const live = this.sessions
			.filter((s) => s.conversationId === conversationId)
			.sort((a, b) => b.startedAt - a.startedAt)[0];
		return live?.status ?? null;
	}

	markConversationAsAgent(conversationId: string, skillId: string, skillTitle: string) {
		this.agentConversations = {
			...this.agentConversations,
			[conversationId]: { skillId, skillTitle }
		};
		saveJson(META_KEY, this.agentConversations);
	}

	startSession(opts: {
		conversationId: string;
		skillId: string;
		skillTitle: string;
		requestText: string;
	}): { sessionId: string; signal: AbortSignal } {
		const id = uid('agent');
		const session: AgentSession = {
			id,
			conversationId: opts.conversationId,
			skillId: opts.skillId,
			skillTitle: opts.skillTitle,
			status: 'pending',
			startedAt: Date.now(),
			requestText: opts.requestText
		};
		this.sessions = [session, ...this.sessions].slice(0, 100);
		this.markConversationAsAgent(opts.conversationId, opts.skillId, opts.skillTitle);
		this.#persistSessions();

		const ac = new AbortController();
		this.#aborts.set(id, ac);
		this.updateSession(id, { status: 'running' });
		return { sessionId: id, signal: ac.signal };
	}

	updateSession(id: string, patch: Partial<AgentSession>) {
		this.sessions = this.sessions.map((s) => (s.id === id ? { ...s, ...patch } : s));
		this.#persistSessions();
	}

	completeSession(id: string, ok: boolean, error?: string) {
		this.updateSession(id, {
			status: ok ? 'completed' : 'failed',
			finishedAt: Date.now(),
			error
		});
		this.#aborts.delete(id);
	}

	/** Drop / cancel a running or pending agent. */
	dropSession(id: string) {
		const ac = this.#aborts.get(id);
		ac?.abort();
		this.#aborts.delete(id);
		this.updateSession(id, { status: 'cancelled', finishedAt: Date.now() });
	}

	dropAliveForConversation(conversationId: string) {
		for (const s of this.aliveSessions.filter((x) => x.conversationId === conversationId)) {
			this.dropSession(s.id);
		}
	}

	dropAllAlive() {
		for (const s of [...this.aliveSessions]) this.dropSession(s.id);
	}

	#persistSessions() {
		// Do not persist abort controllers; strip runtime-only fields.
		const slim = this.sessions.map(({ id, conversationId, skillId, skillTitle, status, startedAt, finishedAt, requestText, error }) => ({
			id,
			conversationId,
			skillId,
			skillTitle,
			status,
			startedAt,
			finishedAt,
			requestText,
			error
		}));
		saveJson(SESSIONS_KEY, slim);
	}
}

export const agentSessionsStore = new AgentSessionsStore();
