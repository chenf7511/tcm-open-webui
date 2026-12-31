import { hospitalRequest } from './hospital';

export type CareQueuedRequest = { id: string; actor_id: string; actor_name: string; kind: string;
	status: string; waiting_ahead?: number; content: unknown; error: string | null; created_at: number };
export const readCareQueue = (id: string) => hospitalRequest<{ items: CareQueuedRequest[]; active: CareQueuedRequest[] }>(`/care/${encodeURIComponent(id)}/requests`);
export const changeCareQueue = (id: string, requestId: string, action: 'cancel' | 'recover') =>
	hospitalRequest(`/care/${encodeURIComponent(id)}/requests/${encodeURIComponent(requestId)}`, 'POST',
		{ action, confirmed_stopped: action === 'recover' });

export type IntakeAnswer = {
	value: string;
	state: 'reported' | 'unknown' | 'deferred' | 'not_applicable' | 'unavailable' | 'declined';
	reason?: string;
	recorded_by?: string;
	recorded_at?: number;
	selected_options?: string[] | null;
};
export type IntakeField = {
	key: string;
	label: string;
	guidance?: string;
	optional?: boolean;
	options?: { value: string; label: string }[];
	screening_options?: { id: string; label: string }[];
	merged_source_keys?: string[];
};
export type CareDocument = {
	id: string;
	kind: 'guidance' | 'wellness' | 'intake';
	status: 'generating' | 'ready' | 'failed';
	body: string;
	reply_message_id?: string | null;
	adopted_body: string | null;
	adopted_at: number | null;
	adopted_by: string | null;
	author: string;
	created_at: number;
	methodology_version: string;
	source_revision: number;
	workflow_state?: CareWorkflowState | null;
	is_current?: boolean;
	source_replies?: { id: string; content: string; author: string; timestamp: number }[];
	source_files?: { id: string; name: string }[];
};
export type CareTask = {
	id: string;
	plan_id: string;
	question: string;
	due_at: number;
	status: 'pending' | 'completed' | 'cancelled';
	response: { body: string; author: string; recorded_at: number } | null;
	author: string;
	revision: number;
};
export type CareWorkflowState = {
	version: string;
	sha256: string;
	adopted_plan: { id: string; body: string; adopted_at: number;
		adopted_by: string; adopted_by_user_id: string | null } | null;
	followups: CareTask[];
	expert_reviews: { id: string; version: number; delivered_at: number; comparison: string;
		clinical_use: string; clinical_note: string; clinical_actor: string | null }[];
};
export type CareSnapshot = {
    generation_pending?: boolean;
    latest_reply?: { id: string; can_review: boolean; kind?: 'intake' | 'wellness' } | null;
    has_legacy_sources?: boolean;
    has_live_conversation?: boolean;
	revision: number;
	intake: Record<string, IntakeAnswer>;
	catalogue: {
		version: string;
		layout_version?: string;
		source_version?: string;
		source_commit?: string;
		additional_fields?: IntakeField[];
		source_fields?: IntakeField[];
		groups: {
			id: string;
			title: string;
			followup_only?: boolean;
			fields: IntakeField[];
			sections?: {
				id: string;
				title: string;
				description?: string;
				fields: IntakeField[];
				followup_only?: boolean;
				female_only?: boolean;
			}[];
		}[];
	};
	client?: { name: string; number: string };
	collection?: { completed: boolean; group_id: string; started: boolean };
	active_plan_id: string | null;
	active_plan: CareDocument | null;
	workflow_state?: CareWorkflowState;
	has_context: boolean;
	documents: CareDocument[];
	tasks: CareTask[];
	server_time: number;
	followup_candidates?: FollowupCandidate[];
	current_guidance_id?: string | null;
	has_unrecorded_conversation?: boolean;
	needs_plan_review?: boolean;
};
export type FollowupCandidate = {
	id: string;
	task_id: string;
	body: string;
	messages: {
		id: string;
		content: string;
		author: string;
		author_id?: string;
		timestamp: number;
	}[];
};
export type TeamTask = CareTask & { resident_id: string; name: string; number: string };
const path = (id: string) => '/care/' + encodeURIComponent(id);
export const readCare = (id: string) => hospitalRequest<CareSnapshot>(path(id));
export const readTeamTasks = () => hospitalRequest<TeamTask[]>('/care/tasks');
export const saveIntake = (
	id: string,
	revision: number,
	answers: Record<string, IntakeAnswer>,
	progress?: { group_id?: string; completed?: boolean }
) =>
	hospitalRequest<{
		revision: number;
		intake: Record<string, IntakeAnswer>;
		collection: CareSnapshot['collection'];
	}>(path(id) + '/intake', 'PUT', { revision, answers, ...progress });
export const prepareCareDocument = (id: string, kind: CareDocument['kind'], retry = false) =>
	hospitalRequest<CareDocument>(path(id) + '/documents', 'POST', { kind, retry });
export const saveCareReply = (id: string, messageId: string, kind: 'wellness' | 'intake') =>
	hospitalRequest<CareDocument>(path(id) + '/replies/' + encodeURIComponent(messageId) + '/document', 'POST', { kind });
export const startCareConversation = (id: string) => hospitalRequest(path(id) + '/start', 'POST');
export const recordCareNote = (id: string, documentId: string, body: string) =>
	hospitalRequest(path(id) + '/documents/' + encodeURIComponent(documentId) + '/record', 'POST', {
		body,
		reviewed: true
	});
export const adoptCarePlan = (
	id: string,
	documentId: string,
	body: string,
	followup_at: string,
	question: string
) =>
	hospitalRequest(path(id) + '/documents/' + encodeURIComponent(documentId) + '/adopt', 'POST', {
		body,
		followup_at,
		question,
		reviewed: true
	});
export const updateCareTask = (
	id: string,
	task: CareTask,
	action: 'respond' | 'snooze' | 'cancel',
	response: string,
	next_at?: string,
	candidate_id?: string
) =>
	hospitalRequest(path(id) + '/tasks/' + encodeURIComponent(task.id), 'POST', {
		revision: task.revision,
		action,
		response,
		next_at: next_at || null,
		candidate_id
	});
export const dismissFollowupCandidate = (id: string, candidateId: string) =>
	hospitalRequest(path(id) + '/candidates/' + encodeURIComponent(candidateId) + '/dismiss', 'POST');
