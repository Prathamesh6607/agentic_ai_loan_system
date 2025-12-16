import os
from dotenv import load_dotenv

# Load environment variables from .env file
load_dotenv()

import json
import uuid
import logging
from flask import Flask, request, jsonify, render_template, send_file
import bleach
from datetime import datetime, timedelta
from langdetect import detect, DetectorFactory
import jwt
import io

DetectorFactory.seed = 0

from agents.master_agent import master_agent
from security.utils import audit, decrypt_value
import db

app = Flask(__name__, template_folder='templates')

# Config from env
JWT_SECRET = os.environ.get('JWT_SECRET', 'dev_jwt_secret')
FLASK_SECRET_KEY = os.environ.get('FLASK_SECRET_KEY', 'dev_flask_secret')
app.config['SECRET_KEY'] = FLASK_SECRET_KEY

logging.basicConfig(level=logging.INFO)

# initialize DB
db.init_db()

# JWT configuration for session tokens
JWT_ALG = 'HS256'
JWT_EXP_HOURS = int(os.environ.get('JWT_EXP_HOURS', '24'))


def beautify_text_for_html(text: str) -> str:
    """Basic beautification: escape & sanitize, preserve paragraphs."""
    safe = bleach.clean(text)
    paragraphs = [p.replace('\n', '<br/>') for p in safe.split('\n\n')]
    return ''.join(f"<p>{p}</p>" for p in paragraphs)


def persist_message(session_id: str, role: str, text: str, language: str):
    ts = datetime.utcnow().isoformat()
    try:
        db.save_message(session_id, role, text, language, ts)
    except Exception:
        pass


def create_session_token(session_id: str, role: str = 'customer') -> str:
    payload = {
        'sid': session_id,
        'role': role,
        'exp': datetime.utcnow() + timedelta(hours=JWT_EXP_HOURS)
    }
    secret = os.environ.get('JWT_SECRET', 'dev_jwt_secret')
    return jwt.encode(payload, secret, algorithm=JWT_ALG)


def verify_jwt_token(token: str):
    secret = os.environ.get('JWT_SECRET', 'dev_jwt_secret')
    try:
        payload = jwt.decode(token, secret, algorithms=[JWT_ALG])
        return payload
    except Exception:
        return None


@app.route('/')
def index():
    return render_template('index.html')


@app.route('/api/chat', methods=['POST'])
def chat():
    """
    Main conversational endpoint for loan application.
    Uses ChatGPT/OpenAI for natural language understanding.
    Manages agentic workflow through master_agent.
    """
    data = request.get_json() or {}
    message = data.get('message', '').strip()
    
    if not message:
        return jsonify({'error': 'message required'}), 400
    
    session_id = data.get('session_id') or str(uuid.uuid4())
    
    # Detect language
    language = data.get('language')
    if not language:
        try:
            language = detect(message)
        except Exception:
            language = 'en'
    
    # Sanitize input
    message = bleach.clean(message)
    
    # Persist user message
    persist_message(session_id, 'user', message, language)
    
    # Process through master agent
    result = master_agent.handle_chat(session_id, message, language)
    
    # Extract response message
    resp_text = result.get('message', 'I apologize, I encountered an issue processing your request.')
    
    # Persist assistant response
    persist_message(session_id, 'assistant', resp_text, language)
    
    # Build response
    response = {
        'session_id': session_id,
        'request_id': result.get('request_id'),
        'response': {
            'text': resp_text,
            'html': beautify_text_for_html(resp_text)
        },
        'stage': result.get('stage'),
        'action': result.get('action'),  # Include action for frontend to handle document panels
        'collected_data': result.get('collected_data', {}),
        'documents': result.get('documents', []),
        'loan_approved': result.get('loan_approved', False),
        'sanction_details': result.get('sanction_details')
    }
    
    audit({'type': 'chat', 'session_id': session_id, 'stage': result.get('stage')})
    
    return jsonify(response)


@app.route('/api/document/upload', methods=['POST'])
def upload_document():
    """
    Handle document uploads for loan application.
    Triggers agentic workflow automatically when all documents are uploaded.
    """
    data = request.get_json() or {}
    session_id = data.get('session_id')
    document_type = data.get('document_type')
    
    if not session_id or not document_type:
        return jsonify({'error': 'session_id and document_type required'}), 400
    
    # Add document to application
    result = master_agent.add_document(session_id, document_type)
    
    audit({'type': 'document_upload', 'session_id': session_id, 'document': document_type})
    
    response = {
        'success': True,
        'documents': result['documents'],
        'missing': result['missing'],
        'complete': result['complete']
    }
    
    # If workflow was triggered (all docs complete), include the result
    if result.get('workflow_triggered'):
        workflow_resp = result.get('workflow_response', {})
        response['workflow_triggered'] = True
        response['stage'] = workflow_resp.get('stage')
        response['loan_approved'] = workflow_resp.get('loan_approved', False)
        response['sanction_details'] = workflow_resp.get('sanction_details')
        response['message'] = workflow_resp.get('message')
        response['workflow_result'] = workflow_resp.get('workflow_result')
    
    return jsonify(response)


@app.route('/api/application/status', methods=['GET'])
def application_status():
    """Get the current status of a loan application."""
    session_id = request.args.get('session_id')
    
    if not session_id:
        return jsonify({'error': 'session_id required'}), 400
    
    app_data = master_agent.get_or_create_application(session_id)
    
    return jsonify(app_data.to_dict())


@app.route('/api/application/process', methods=['POST'])
def process_application():
    """
    Manually trigger the next step in the loan process.
    Useful for progressing after document upload.
    """
    data = request.get_json() or {}
    session_id = data.get('session_id')
    action = data.get('action', 'auto')
    
    if not session_id:
        return jsonify({'error': 'session_id required'}), 400
    
    app_data = master_agent.get_or_create_application(session_id)
    result = {}
    
    if action == 'verify' or (action == 'auto' and app_data.is_documents_complete()):
        result = master_agent.run_verification(app_data)
    elif action == 'cibil_check' or (action == 'auto' and app_data.verification_status == 'verified'):
        result = master_agent.run_cibil_check(app_data)
    elif action == 'sanction' or (action == 'auto' and app_data.cibil_result and app_data.cibil_result.get('eligible')):
        result = master_agent.run_sanction(app_data)
    
    return jsonify({
        'session_id': session_id,
        'stage': app_data.stage,
        'action_result': result,
        'application': app_data.to_dict()
    })


@app.route('/api/history', methods=['GET'])
def history():
    """Get conversation history for a session."""
    session_id = request.args.get('session_id')
    if not session_id:
        return jsonify({'error': 'session_id required'}), 400
    try:
        rows = db.get_messages(session_id, limit=500)
        return jsonify({'session_id': session_id, 'messages': rows})
    except Exception:
        return jsonify({'session_id': session_id, 'messages': []})


@app.route('/api/session', methods=['POST'])
def create_session():
    """Issue a JWT session token."""
    data = request.get_json() or {}
    session_id = data.get('session_id') or str(uuid.uuid4())
    token = create_session_token(session_id)
    audit({'type': 'session_created', 'session_id': session_id})
    return jsonify({'session_id': session_id, 'token': token})


@app.route('/api/letter/download', methods=['GET'])
def download_letter():
    """Download the sanction letter for an approved loan."""
    request_id = request.args.get('request_id')
    session_id = request.args.get('session_id')
    
    if not request_id and not session_id:
        return jsonify({'error': 'request_id or session_id required'}), 400
    
    # Find the letter file
    letters_dir = os.path.join(os.path.dirname(__file__), 'letters')
    
    # Try to find by request_id or session_id
    filename = None
    if request_id:
        filename = os.path.join(letters_dir, f"{request_id}.enc")
    
    if not filename or not os.path.exists(filename):
        # Try to get from application
        if session_id:
            app_data = master_agent.applications.get(session_id)
            if app_data and app_data.sanction_result:
                letter_path = app_data.sanction_result.get('letter_path')
                if letter_path and os.path.exists(letter_path):
                    filename = letter_path
    
    if not filename or not os.path.exists(filename):
        return jsonify({'error': 'Letter not found'}), 404
    
    try:
        with open(filename, 'rb') as f:
            enc = f.read()
        plain = decrypt_value(enc)
        bio = io.BytesIO(plain.encode('utf-8'))
        bio.seek(0)
        return send_file(bio, as_attachment=True, 
                        download_name=f"sanction_letter_{request_id or session_id}.txt", 
                        mimetype='text/plain')
    except Exception as e:
        return jsonify({'error': 'Failed to decrypt letter', 'details': str(e)}), 500


# Legacy endpoint for backward compatibility
@app.route('/api/loan', methods=['POST'])
def loan_request():
    """Legacy loan request endpoint."""
    body = request.get_json() or {}
    allowed_fields = ['amount', 'term', 'name', 'ssn', 'income', 'email', 'language',
                      'loan_amount', 'loan_tenure', 'monthly_income', 'phone']
    sanitized = {k: bleach.clean(str(v)) for k, v in body.items() if k in allowed_fields}
    
    request_id = str(uuid.uuid4())
    audit({'type': 'loan_submitted', 'request_id': request_id})
    
    master_agent.handle_request_async(request_id, sanitized)
    return jsonify({'status': 'accepted', 'request_id': request_id})


@app.route('/api/test/bypass', methods=['POST'])
def test_bypass():
    """
    TEST ONLY: Bypass data collection and directly trigger workflow.
    Creates a test application with mock data and triggers approval.
    """
    data = request.get_json() or {}
    session_id = data.get('session_id') or str(uuid.uuid4())
    
    audit({'type': 'test_bypass', 'session_id': session_id})
    
    # Get or create application
    app_data = master_agent.get_or_create_application(session_id)
    
    # Fill with test data
    app_data.collected_data = {
        'name': data.get('name', 'Test User'),
        'email': data.get('email', 'test@example.com'),
        'phone': data.get('phone', '9876543210'),
        'monthly_income': float(data.get('monthly_income', 100000)),
        'employment_type': data.get('employment_type', 'salaried'),
        'loan_amount': float(data.get('loan_amount', 5000)),  # Small amount for fast-track
        'loan_purpose': data.get('loan_purpose', 'personal')
    }
    
    # Add income proof document (required for fast-track)
    app_data.documents = ['income_proof']
    
    # Check fast-track eligibility
    is_fast_track = app_data.is_fast_track_eligible()
    
    # Trigger the workflow
    app_data.stage = 'processing'
    workflow_response = master_agent._trigger_agentic_workflow(app_data)
    
    return jsonify({
        'success': True,
        'session_id': session_id,
        'fast_track': is_fast_track,
        'stage': app_data.stage,
        'workflow_response': workflow_response,
        'loan_approved': app_data.sanction_result and app_data.sanction_result.get('status') == 'approved',
        'sanction_details': app_data.sanction_result
    })


if __name__ == '__main__':
    port = int(os.environ.get('PORT', '5678'))
    debug = os.environ.get('FLASK_DEBUG', '1') == '1'
    host = '0.0.0.0' if os.environ.get('PUBLIC', '0') == '1' else '127.0.0.1'
    
    print(f"Starting Agentic Loan System on http://{host}:{port}")
    print("Set OPENAI_API_KEY environment variable for ChatGPT integration")
    
    app.run(host=host, port=port, debug=debug)
