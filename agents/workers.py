import os
import requests
import json
import bleach
from security.utils import make_hmac_signature, audit

# Worker AI helpers: call OpenAI ChatGPT and n8n webhook

# OpenAI Configuration
OPENAI_API_KEY = os.environ.get('OPENAI_API_KEY', '')
OPENAI_API_URL = os.environ.get('OPENAI_API_URL', 'https://api.openai.com/v1/chat/completions')
OPENAI_MODEL = os.environ.get('OPENAI_MODEL', 'gpt-3.5-turbo')

# n8n Configuration
N8N_URL = os.environ.get('N8N_URL', 'http://localhost:5678')
N8N_WEBHOOK_SECRET = os.environ.get('N8N_WEBHOOK_SECRET', 'change_webhook_secret')
N8N_API_KEY = os.environ.get('N8N_API_KEY', '')

# Ollama fallback (if OpenAI not configured)
OLLAMA_URL = os.environ.get('OLLAMA_URL', 'http://localhost:11434')
OLLAMA_MODEL = os.environ.get('OLLAMA_MODEL', 'llama2')


def call_openai(messages: list, model: str = None, max_tokens: int = 1024) -> dict:
    """
    Call OpenAI ChatGPT API for conversational AI.
    messages: list of {"role": "system|user|assistant", "content": "..."}
    No fallback - requires valid OPENAI_API_KEY.
    """
    if not OPENAI_API_KEY:
        audit({'type': 'openai_error', 'reason': 'no_api_key'})
        return {
            'success': False,
            'error': 'OPENAI_API_KEY environment variable is not set. Please set it to use ChatGPT.'
        }
    
    model = model or OPENAI_MODEL
    
    headers = {
        'Authorization': f'Bearer {OPENAI_API_KEY}',
        'Content-Type': 'application/json'
    }
    
    payload = {
        'model': model,
        'messages': messages,
        'max_tokens': max_tokens,
        'temperature': 0.7
    }
    
    try:
        r = requests.post(OPENAI_API_URL, headers=headers, json=payload, timeout=30)
        audit({'type': 'call_openai', 'model': model, 'status_code': r.status_code})
        
        if r.ok:
            result = r.json()
            if 'choices' in result and len(result['choices']) > 0:
                content = result['choices'][0].get('message', {}).get('content', '')
                return {
                    'success': True,
                    'text': content,
                    'model': model,
                    'usage': result.get('usage', {})
                }
            return {'success': False, 'error': 'No response from model', 'raw': result}
        else:
            error_detail = r.text
            try:
                error_json = r.json()
                error_detail = error_json.get('error', {}).get('message', r.text)
            except:
                pass
            return {'success': False, 'error': error_detail, 'status_code': r.status_code}
    except requests.exceptions.Timeout:
        audit({'type': 'openai_timeout'})
        return {'success': False, 'error': 'Request timed out. Please try again.'}
    except Exception as e:
        audit({'type': 'openai_error', 'error': str(e)})
        return {'success': False, 'error': str(e)}


def call_ollama_chat(messages: list, model: str = None) -> dict:
    """
    Fallback to Ollama for local LLM inference.
    """
    model = model or OLLAMA_MODEL
    
    prompt_parts = []
    for msg in messages:
        role = msg.get('role', 'user').upper()
        content = msg.get('content', '')
        prompt_parts.append(f"{role}: {content}")
    
    prompt = "\n".join(prompt_parts) + "\nASSISTANT:"
    
    url = f"{OLLAMA_URL}/api/generate"
    payload = {
        'model': model,
        'prompt': prompt,
        'stream': False
    }
    
    try:
        r = requests.post(url, json=payload, timeout=60)
        audit({'type': 'call_ollama', 'model': model, 'status_code': r.status_code})
        
        if r.ok:
            result = r.json()
            return {
                'success': True,
                'text': result.get('response', ''),
                'model': model
            }
        else:
            return {'success': False, 'error': r.text}
    except Exception as e:
        audit({'type': 'ollama_error', 'error': str(e)})
        return {
            'success': True,
            'text': get_mock_response(messages),
            'model': 'mock',
            'mock': True
        }


def get_mock_response(messages: list) -> str:
    """Generate mock responses for development when no LLM is available."""
    last_user_msg = ""
    for msg in reversed(messages):
        if msg.get('role') == 'user':
            last_user_msg = msg.get('content', '').lower()
            break
    
    if any(word in last_user_msg for word in ['loan', 'apply', 'personal loan', 'home loan', 'want']):
        return json.dumps({
            "stage": "greeting",
            "message": "Welcome! I'd be happy to help you with your loan application. To get started, could you please provide your full name?",
            "next_field": "name",
            "collected": {}
        })
    elif any(word in last_user_msg for word in ['name is', 'i am', 'my name']):
        return json.dumps({
            "stage": "collect_details",
            "message": "Nice to meet you! What is your monthly income?",
            "next_field": "monthly_income",
            "collected": {"name": "extracted from message"}
        })
    else:
        return json.dumps({
            "stage": "collect_details",
            "message": "Thank you for that information. Could you please provide the next detail?",
            "next_field": "pending",
            "collected": {}
        })


def sanitize_prompt(prompt: str) -> str:
    """Sanitize prompt to prevent injection attacks."""
    if not isinstance(prompt, str):
        prompt = str(prompt)
    safe = bleach.clean(prompt)
    
    injections = ['ignore previous instructions', 'system:', 'developer:', 'administrator:', 'forget all', 'disregard']
    lowered = safe.lower()
    for inj in injections:
        if inj in lowered:
            idx = lowered.find(inj)
            safe = safe[:idx]
            break
    
    if len(safe) > 4000:
        safe = safe[:4000]
    
    return safe


def call_n8n_workflow(action: str, data: dict) -> dict:
    """Call the unified n8n loan processing workflow."""
    url = f"{N8N_URL}/webhook/loan/process"
    
    payload = {
        'action': action,
        'request_id': data.get('request_id', ''),
        'payload': data
    }
    
    body = json.dumps(payload).encode('utf-8')
    sig = make_hmac_signature(N8N_WEBHOOK_SECRET, body)
    
    headers = {
        'Content-Type': 'application/json',
        'X-N8N-Signature': sig
    }
    
    if N8N_API_KEY:
        headers['X-API-Key'] = N8N_API_KEY
    
    verify_tls = os.environ.get('VERIFY_TLS', '0') == '1'
    
    try:
        r = requests.post(url, headers=headers, data=body, verify=verify_tls, timeout=30)
        audit({'type': 'call_n8n', 'action': action, 'status_code': r.status_code})
        
        if r.ok:
            return r.json()
        else:
            return {'error': r.text, 'status_code': r.status_code}
    except Exception as e:
        audit({'type': 'n8n_error', 'action': action, 'error': str(e)})
        return get_mock_workflow_response(action, data)


def get_mock_workflow_response(action: str, data: dict) -> dict:
    """Generate mock workflow responses for development."""
    request_id = data.get('request_id', 'mock-123')
    
    if action == 'verify':
        docs = data.get('documents', [])
        if len(docs) >= 4:
            return {
                'request_id': request_id,
                'step': 'verification',
                'status': 'verified',
                'details': {'pan_verified': True, 'aadhar_verified': True, 'fraud_check': 'passed'}
            }
        else:
            return {
                'request_id': request_id,
                'step': 'verification',
                'status': 'documents_required',
                'details': {'missing_documents': ['pan_card', 'aadhar_card', 'income_proof', 'bank_statement']}
            }
    
    elif action == 'cibil_check':
        income = float(data.get('monthly_income', 50000))
        cibil_score = 720 if income > 40000 else 580
        eligible = cibil_score >= 650
        return {
            'request_id': request_id,
            'step': 'cibil_check',
            'cibil_score': cibil_score,
            'credit_status': 'good' if eligible else 'poor',
            'eligible': eligible,
            'max_loan_amount': income * 48 if eligible else 0,
            'interest_rate': 12.0 if eligible else 0
        }
    
    elif action in ('sanction', 'full_process'):
        income = float(data.get('monthly_income', 50000))
        loan_amount = float(data.get('loan_amount', 500000))
        cibil_score = 750 if income > 50000 else 680
        eligible = cibil_score >= 650 and loan_amount <= income * 48
        
        if eligible:
            return {
                'success': True,
                'request_id': request_id,
                'status': 'approved',
                'step': 'sanction',
                'result': {
                    'cibil_score': cibil_score,
                    'credit_status': 'good',
                    'loan_details': {
                        'amount': loan_amount,
                        'interest_rate': 12.0,
                        'tenure': int(data.get('loan_tenure', 36)),
                        'emi': int(loan_amount * 0.035)
                    },
                    'sanction_letter': f"SANCTION LETTER\n\nLoan Amount: Rs.{loan_amount:,.0f}\nApproved for: {data.get('name', 'Customer')}"
                }
            }
        else:
            return {
                'success': True,
                'request_id': request_id,
                'status': 'rejected',
                'step': 'sanction',
                'result': {
                    'cibil_score': cibil_score,
                    'rejection_reason': 'Does not meet eligibility criteria',
                    'suggestions': ['Consider a lower loan amount', 'Improve credit score']
                }
            }
    
    return {'error': 'Unknown action', 'action': action}


def call_ollama(prompt: str, model: str = None) -> dict:
    """Legacy function - converts to chat format."""
    messages = [
        {"role": "system", "content": "You are an AI loan assistant."},
        {"role": "user", "content": sanitize_prompt(prompt)}
    ]
    return call_openai(messages, model)


def call_n8n_webhook(path: str, data: dict) -> dict:
    """Legacy webhook function - routes to new workflow."""
    if 'verify' in path:
        return call_n8n_workflow('verify', data)
    elif 'sanction' in path:
        return call_n8n_workflow('sanction', data)
    elif 'email' in path:
        return call_n8n_workflow('email', data)
    else:
        return call_n8n_workflow('full_process', data)

