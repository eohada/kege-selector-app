(function attachSafeMathExpression(global) {
  'use strict';

  const MAX_EXPRESSION_LENGTH = 256;
  const MAX_TOKENS = 128;
  const MAX_PARSE_DEPTH = 16;
  const MAX_AST_NODES = 128;
  const MAX_EVALUATION_STEPS = 256;
  const MAX_ABSOLUTE_RESULT = 1e100;
  const FUNCTIONS = new Set([
    'abs', 'acos', 'asin', 'atan', 'cos', 'exp', 'ln', 'log', 'log10', 'sin', 'sqrt', 'tan',
  ]);
  const CONSTANTS = Object.freeze({ e: Math.E, pi: Math.PI });

  function fail(message) {
    throw new Error(message);
  }

  function enforceAstDepth(ast) {
    function visit(node, depth) {
      if (depth > MAX_PARSE_DEPTH) fail('Слишком много вложенных операций.');
      if (node.type === 'unary' || node.type === 'function' || node.type === 'not') {
        visit(node.argument, depth + 1);
      } else if (node.type === 'binary' || node.type === 'boolean-binary') {
        visit(node.left, depth + 1);
        visit(node.right, depth + 1);
      }
    }
    visit(ast, 1);
  }

  function tokenizeMath(source) {
    const text = String(source ?? '');
    if (!text.trim()) fail('Введите математическое выражение.');
    if (text.length > MAX_EXPRESSION_LENGTH) fail('Выражение слишком длинное (максимум 256 символов).');

    const tokens = [];
    let index = 0;
    while (index < text.length) {
      const current = text[index];
      if (/\s/.test(current)) {
        index += 1;
        continue;
      }

      const rest = text.slice(index);
      const numberMatch = rest.match(/^(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?/i);
      if (numberMatch) {
        const value = Number(numberMatch[0]);
        if (!Number.isFinite(value) || Math.abs(value) > 1e12) fail('Числовая константа вне допустимого диапазона.');
        tokens.push({ type: 'number', value });
        index += numberMatch[0].length;
      } else {
        const identifierMatch = rest.match(/^[a-z]+/i);
        if (identifierMatch) {
          tokens.push({ type: 'identifier', value: identifierMatch[0].toLowerCase() });
          index += identifierMatch[0].length;
        } else if (rest.startsWith('**')) {
          tokens.push({ type: 'operator', value: '^' });
          index += 2;
        } else if ('+-*/%^(),'.includes(current)) {
          tokens.push({ type: current === '(' || current === ')' || current === ',' ? current : 'operator', value: current });
          index += 1;
        } else {
          fail('Используйте числа, x, pi, e, скобки и разрешённые математические операции.');
        }
      }

      if (tokens.length > MAX_TOKENS) fail('В выражении слишком много элементов.');
    }

    tokens.push({ type: 'eof', value: '' });
    return tokens;
  }

  function parseMathExpression(source) {
    const tokens = tokenizeMath(source);
    let index = 0;
    let depth = 0;
    let nodes = 0;
    const peek = () => tokens[index];
    const consume = () => tokens[index++];
    const createNode = (node) => {
      nodes += 1;
      if (nodes > MAX_AST_NODES) fail('В выражении слишком много операций.');
      return node;
    };
    const withDepth = (callback) => {
      depth += 1;
      if (depth > MAX_PARSE_DEPTH) {
        depth -= 1;
        fail('Слишком много вложенных скобок или операций.');
      }
      try {
        return callback();
      } finally {
        depth -= 1;
      }
    };

    function parseAdditive() {
      let node = parseMultiplicative();
      while (peek().type === 'operator' && (peek().value === '+' || peek().value === '-')) {
        const operator = consume().value;
        node = createNode({ type: 'binary', operator, left: node, right: parseMultiplicative() });
      }
      return node;
    }

    function startsPrimary(token) {
      return token.type === 'number' || token.type === 'identifier' || token.type === '(';
    }

    function parseMultiplicative() {
      let node = parseUnary();
      while (true) {
        const token = peek();
        if (token.type === 'operator' && ['*', '/', '%'].includes(token.value)) {
          const operator = consume().value;
          node = createNode({ type: 'binary', operator, left: node, right: parseUnary() });
        } else if (startsPrimary(token)) {
          node = createNode({ type: 'binary', operator: '*', left: node, right: parseUnary() });
        } else {
          return node;
        }
      }
    }

    function parseUnary() {
      if (peek().type === 'operator' && ['+', '-'].includes(peek().value)) {
        const operator = consume().value;
        return withDepth(() => createNode({ type: 'unary', operator, argument: parseUnary() }));
      }
      return parsePower();
    }

    function parsePower() {
      const left = parsePrimary();
      if (peek().type === 'operator' && peek().value === '^') {
        consume();
        const right = withDepth(parseUnary);
        return createNode({ type: 'binary', operator: '^', left, right });
      }
      return left;
    }

    function parsePrimary() {
      const token = peek();
      if (token.type === 'number') {
        consume();
        return createNode({ type: 'number', value: token.value });
      }
      if (token.type === 'identifier') {
        consume();
        if (token.value === 'x') return createNode({ type: 'variable', name: 'x' });
        if (Object.prototype.hasOwnProperty.call(CONSTANTS, token.value)) {
          return createNode({ type: 'number', value: CONSTANTS[token.value] });
        }
        if (!FUNCTIONS.has(token.value) || peek().type !== '(') fail('Неизвестная переменная или функция.');
        consume();
        const argument = withDepth(parseAdditive);
        if (peek().type !== ')') fail('Проверьте закрывающую скобку функции.');
        consume();
        return createNode({ type: 'function', name: token.value, argument });
      }
      if (token.type === '(') {
        consume();
        const expression = withDepth(parseAdditive);
        if (peek().type !== ')') fail('Проверьте скобки в выражении.');
        consume();
        return expression;
      }
      fail('Ожидалось число, переменная или функция.');
    }

    const ast = parseAdditive();
    if (peek().type !== 'eof') fail('В выражении есть лишние или неподдерживаемые символы.');
    enforceAstDepth(ast);
    return ast;
  }

  function evaluateMathExpression(ast, variables = {}) {
    let steps = 0;
    function evaluate(node, depth) {
      steps += 1;
      if (steps > MAX_EVALUATION_STEPS || depth > MAX_PARSE_DEPTH) fail('Вычисление превысило допустимую сложность.');
      let value;
      if (node.type === 'number') value = node.value;
      else if (node.type === 'variable') {
        value = Number(variables[node.name]);
        if (!Number.isFinite(value)) fail('Для выражения не задано значение x.');
      } else if (node.type === 'unary') {
        const argument = evaluate(node.argument, depth + 1);
        value = node.operator === '-' ? -argument : argument;
      } else if (node.type === 'binary') {
        const left = evaluate(node.left, depth + 1);
        const right = evaluate(node.right, depth + 1);
        if (node.operator === '+') value = left + right;
        else if (node.operator === '-') value = left - right;
        else if (node.operator === '*') value = left * right;
        else if (node.operator === '/') value = right === 0 ? NaN : left / right;
        else if (node.operator === '%') value = right === 0 ? NaN : left % right;
        else if (node.operator === '^') value = Math.abs(right) > 100 ? NaN : Math.pow(left, right);
      } else if (node.type === 'function') {
        const argument = evaluate(node.argument, depth + 1);
        if (node.name === 'abs') value = Math.abs(argument);
        else if (node.name === 'acos') value = Math.acos(argument);
        else if (node.name === 'asin') value = Math.asin(argument);
        else if (node.name === 'atan') value = Math.atan(argument);
        else if (node.name === 'cos') value = Math.cos(argument);
        else if (node.name === 'exp') value = Math.exp(argument);
        else if (node.name === 'ln' || node.name === 'log') value = argument > 0 ? Math.log(argument) : NaN;
        else if (node.name === 'log10') value = argument > 0 ? Math.log10(argument) : NaN;
        else if (node.name === 'sin') value = Math.sin(argument);
        else if (node.name === 'sqrt') value = argument >= 0 ? Math.sqrt(argument) : NaN;
        else if (node.name === 'tan') value = Math.tan(argument);
      } else {
        fail('Некорректное математическое выражение.');
      }
      return Number.isFinite(value) && Math.abs(value) <= MAX_ABSOLUTE_RESULT ? value : NaN;
    }

    return evaluate(ast, 0);
  }

  function tokenizeBoolean(source) {
    const text = String(source ?? '');
    if (!text.trim()) fail('Введите логическое выражение.');
    if (text.length > MAX_EXPRESSION_LENGTH) fail('Выражение слишком длинное (максимум 256 символов).');

    const tokens = [];
    let index = 0;
    while (index < text.length) {
      if (/\s/.test(text[index])) {
        index += 1;
        continue;
      }
      const rest = text.slice(index);
      const operator = rest.match(/^(<->|↔|->|→|and\b|or\b|not\b|xor\b)/i);
      if (operator) {
        const value = operator[0].toLowerCase();
        tokens.push({ type: 'operator', value: value === '↔' ? '<->' : (value === '→' ? '->' : value) });
        index += operator[0].length;
      } else if ('()&|^!'.includes(text[index])) {
        const value = text[index++];
        const normalized = { '&': 'and', '|': 'or', '^': 'xor', '!': 'not' }[value] || value;
        tokens.push({ type: normalized === '(' || normalized === ')' ? normalized : 'operator', value: normalized });
      } else {
        const word = rest.match(/^[a-z]+/i);
        if (word && ['true', 'false'].includes(word[0].toLowerCase())) {
          tokens.push({ type: 'constant', value: word[0].toLowerCase() === 'true' });
          index += word[0].length;
        } else if (/[a-z]/i.test(text[index])) {
          tokens.push({ type: 'variable', value: text[index].toUpperCase() });
          index += 1;
        } else {
          fail('Используйте переменные A–Z, скобки и операции NOT, AND, XOR, OR, →, ↔.');
        }
      }
      if (tokens.length > MAX_TOKENS) fail('В выражении слишком много элементов.');
    }
    tokens.push({ type: 'eof', value: '' });
    return tokens;
  }

  function parseBooleanExpression(source) {
    const tokens = tokenizeBoolean(source);
    let index = 0;
    let depth = 0;
    let nodes = 0;
    const variables = new Set();
    const peek = () => tokens[index];
    const consume = () => tokens[index++];
    const createNode = (node) => {
      nodes += 1;
      if (nodes > MAX_AST_NODES) fail('В выражении слишком много операций.');
      return node;
    };
    const withDepth = (callback) => {
      depth += 1;
      if (depth > MAX_PARSE_DEPTH) {
        depth -= 1;
        fail('Слишком много вложенных скобок или операций.');
      }
      try {
        return callback();
      } finally {
        depth -= 1;
      }
    };
    const precedence = { '<->': 1, '->': 2, or: 3, xor: 4, and: 5 };

    function parsePrimary() {
      const token = peek();
      if (token.type === 'operator' && token.value === 'not') {
        consume();
        return withDepth(() => createNode({ type: 'not', argument: parsePrimary() }));
      }
      if (token.type === '(') {
        consume();
        const expression = withDepth(() => parseBinary(1));
        if (peek().type !== ')') fail('Проверьте скобки в логическом выражении.');
        consume();
        return expression;
      }
      if (token.type === 'constant') {
        consume();
        return createNode({ type: 'constant', value: token.value });
      }
      if (token.type === 'variable') {
        consume();
        variables.add(token.value);
        return createNode({ type: 'variable', name: token.value });
      }
      fail('Ожидалась переменная, TRUE, FALSE или скобка.');
    }

    function parseBinary(minPrecedence) {
      let left = parsePrimary();
      while (peek().type === 'operator' && precedence[peek().value] >= minPrecedence) {
        const operator = consume().value;
        const currentPrecedence = precedence[operator];
        const nextPrecedence = operator === '->' ? currentPrecedence : currentPrecedence + 1;
        const right = withDepth(() => parseBinary(nextPrecedence));
        left = createNode({ type: 'boolean-binary', operator, left, right });
      }
      return left;
    }

    const ast = parseBinary(1);
    if (peek().type !== 'eof') fail('В выражении есть лишние или неподдерживаемые символы.');
    if (variables.size > 4) fail('Таблица поддерживает не более четырёх переменных.');
    enforceAstDepth(ast);
    return { ast, variables: Array.from(variables).sort() };
  }

  function evaluateBooleanExpression(ast, values = {}) {
    let steps = 0;
    function evaluate(node, depth) {
      steps += 1;
      if (steps > MAX_EVALUATION_STEPS || depth > MAX_PARSE_DEPTH) fail('Вычисление превысило допустимую сложность.');
      if (node.type === 'constant') return node.value;
      if (node.type === 'variable') {
        if (!Object.prototype.hasOwnProperty.call(values, node.name)) fail('Для переменной не задано значение.');
        return Boolean(values[node.name]);
      }
      if (node.type === 'not') return !evaluate(node.argument, depth + 1);
      if (node.type === 'boolean-binary') {
        const left = evaluate(node.left, depth + 1);
        const right = evaluate(node.right, depth + 1);
        if (node.operator === 'and') return left && right;
        if (node.operator === 'or') return left || right;
        if (node.operator === 'xor') return left !== right;
        if (node.operator === '->') return !left || right;
        if (node.operator === '<->') return left === right;
      }
      fail('Некорректное логическое выражение.');
    }
    return evaluate(ast, 0);
  }

  global.BooSafeMathExpression = Object.freeze({
    MAX_EXPRESSION_LENGTH,
    parseMathExpression,
    evaluateMathExpression,
    parseBooleanExpression,
    evaluateBooleanExpression,
  });
})(window);
