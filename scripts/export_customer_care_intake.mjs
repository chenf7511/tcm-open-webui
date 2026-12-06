// Read committed production definitions; never execute the React application.
import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import ts from 'typescript';

const [source, revision = 'HEAD'] = process.argv.slice(2);
const git = (...args) => execFileSync('git', ['-C', source, ...args], { encoding: 'utf8' });
const commit = git('rev-parse', revision).trim();
const files = {};
const read = (path) => {
	const body = git('show', `${commit}:${path}`);
	files[path] = createHash('sha256').update(body).digest('hex');
	return body;
};
const intakeCode = read('app/consultation/intake_fields.py');
const triageCode = read('app/consultation/triage.py');
const pageCode = read('web-clinician/src/pages/EncounterWorkspacePage.tsx');
const workspaceCode = read('web-clinician/src/pages/CurrentStateWorkspace.tsx');
read('web-clinician/src/pages/ChiefComplaintSafetyStep.tsx');
read('app/consultation/schemas.py');
read('app/schemas.py');

function literal(node, omit = new Set()) {
	if (ts.isAsExpression(node)) return literal(node.expression, omit);
	if (ts.isStringLiteral(node) || ts.isNumericLiteral(node)) return node.text;
	if (node.kind === ts.SyntaxKind.TrueKeyword) return true;
	if (node.kind === ts.SyntaxKind.FalseKeyword) return false;
	if (ts.isArrayLiteralExpression(node)) return node.elements.map((item) => literal(item, omit));
	if (ts.isObjectLiteralExpression(node))
		return Object.fromEntries(
			node.properties
				.filter((property) => ts.isPropertyAssignment(property) && !omit.has(property.name.text))
				.map((property) => [property.name.text, literal(property.initializer, omit)])
		);
	throw new Error(`Nonliteral presentation value: ${node.getText().slice(0, 70)}`);
}

function constant(code, name, omit = new Set()) {
	const ast = ts.createSourceFile(
		'production.tsx',
		code,
		ts.ScriptTarget.Latest,
		true,
		ts.ScriptKind.TSX
	);
	let result;
	const visit = (node) => {
		if (ts.isVariableDeclaration(node) && node.name.getText(ast) === name)
			result = literal(node.initializer, omit);
		ts.forEachChild(node, visit);
	};
	visit(ast);
	if (!result) throw new Error(`Missing production presentation: ${name}`);
	return result;
}

const parsed = JSON.parse(
	execFileSync(
		process.env.PYTHON || 'python',
		[
			'-c',
			`
import ast,json,sys
source=json.load(sys.stdin)
namespace={}
exec(compile(source['intake'], 'intake_fields.py', 'exec'), namespace)
rules=next(ast.literal_eval(n.value) for n in ast.parse(source['triage']).body
           if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='RULES' for t in n.targets))
print(json.dumps({'catalogue':namespace['catalogue'](), 'screening_categories':[{'id':i,'label':l} for i,l,_ in rules]}))
`
		],
		{
			input: JSON.stringify({ intake: intakeCode, triage: triageCode }),
			encoding: 'utf8',
			env: { ...process.env, PYTHONIOENCODING: 'utf-8' }
		}
	)
);

process.stdout.write(
	JSON.stringify({
		source_repository: 'chenf7511/tcm-agent',
		source_commit: commit,
		source_version: git('show', `${commit}:VERSION`).trim(),
		source_files: files,
		catalogue: parsed.catalogue,
		presentation: {
			route: '/web/new',
			sections: constant(pageCode, 'simplifiedSections'),
			field_copy: constant(pageCode, 'simplifiedFieldCopy', new Set(['guidance'])),
			merged_groups: constant(workspaceCode, 'mergedGroupCopy', new Set(['fallbackGuidance'])),
			screening_categories: parsed.screening_categories
		},
		profile_source: 'app/schemas.py:ConsultationProfileInput',
		chief_complaint_source: 'web-clinician/src/pages/ChiefComplaintSafetyStep.tsx'
	})
);
