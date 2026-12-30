// Test-only: stand-ins for the one tier1 class the shim must not link for real.
//
// KeyValues owns a global CExpressionEvaluator, so linking KeyValues pulls in
// tier1/exprevaluator.cpp, which pulls in ConVarRef and tier1/convar.cpp. That
// translation unit has static initialisers that allocate ConVars through the
// game's memory system; a DYLD shim runs its initialisers before tier0 is up, so
// linking it crashes the game at launch. The harness never evaluates a
// conditional KeyValue, so the shim supplies inert definitions instead: no
// expression is ever parsed, nothing in the game changes.
#include "exprevaluator.h"
#include "tier1/convar.h"

CExpressionEvaluator::CExpressionEvaluator() {
    m_ExprTree = nullptr;
    m_pExpression = nullptr;
    m_pGetSymbolProc = nullptr;
    m_pSyntaxErrorProc = nullptr;
    m_bSetup = false;
}

CExpressionEvaluator::~CExpressionEvaluator() {
}

bool CExpressionEvaluator::Evaluate(bool &result, const char *infix_expression,
                                    GetSymbolProc_t get_symbol, SyntaxErrorProc_t syntax_error) {
    (void)infix_expression;
    (void)get_symbol;
    (void)syntax_error;
    result = false;
    return false;
}

bool FreeTypeSymbolProc(const char *key) {
    (void)key;
    return false;
}

// KeyValues refers to ConVarRef for "$conditional" values. The harness never
// asks for one, and the real implementation lives in convar.cpp, whose static
// initialisers allocate through the game's memory system before it exists.
ConVarRef::ConVarRef(const char *name) {
    (void)name;
    m_pConVar = nullptr;
    m_pConVarState = nullptr;
}

bool ConVarRef::IsValid() const {
    return false;
}
