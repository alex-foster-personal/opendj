import { DEFAULT_TAIL_DUCK_PREFS, parseTailDuckDb } from './tail-duck';

let _depthDb: number = DEFAULT_TAIL_DUCK_PREFS['fx.tail_duck_db'];

export function tailDuckDepthDb(): number {
	return _depthDb;
}

export function setTailDuckDepthDb(raw: unknown, where: string): void {
	_depthDb = parseTailDuckDb(raw, where);
}
