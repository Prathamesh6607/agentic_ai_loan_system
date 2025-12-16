"""
Master Agent - Agentic AI Loan Processing System
Uses intelligent rule-based extraction for data collection (no external LLM required).
Triggers agentic workflow automatically after data + documents collected.
"""

import os
import re
import json
import uuid
import threading
from typing import Dict, Optional, List
from datetime import datetime

from agents.workers import call_n8n_workflow
from security.utils import audit, encrypt_value

LETTERS_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'letters')
os.makedirs(LETTERS_DIR, exist_ok=True)

# Required fields for loan application
REQUIRED_FIELDS = {
    'name': {'prompt': '👤 What is your full name?'},
    'email': {'prompt': '📧 What is your email address?'},
    'phone': {'prompt': '📱 What is your 10-digit mobile number?'},
    'monthly_income': {'prompt': '💰 What is your monthly income? (e.g., 50000 or 50k)'},
    'employment_type': {'prompt': '💼 What is your employment type? (salaried / self-employed / business)'},
    'loan_amount': {'prompt': '🏦 How much loan do you need? (e.g., 100000 or 1 lakh)'},
    'loan_purpose': {'prompt': '🎯 What is the purpose of this loan? (bike / car / home / education / personal / business)'}
}

REQUIRED_DOCUMENTS = ['pan_card', 'aadhar_card', 'income_proof', 'bank_statement']

# Fast-track: If loan amount <= 10% of income, only income_proof required
FAST_TRACK_DOCUMENTS = ['income_proof']
FAST_TRACK_THRESHOLD = 0.10  # 10% of income

STAGES = ['greeting', 'collecting', 'documents', 'verification', 'cibil_check', 'sanction', 'completed', 'rejected']


class SmartExtractor:
    """Intelligent rule-based information extractor."""
    
    @staticmethod
    def extract_name(text: str) -> Optional[str]:
        """Extract name from text."""
        text = text.strip()
        
        # Patterns: "my name is X", "I am X", "I'm X", "call me X"
        patterns = [
            r"(?:my name is|i am|i'm|this is|call me|name[:\s]+)\s*([A-Za-z]+(?:\s+[A-Za-z]+){0,3})",
        ]
        
        for pattern in patterns:
            match = re.search(pattern, text, re.IGNORECASE)
            if match:
                name = match.group(1).strip()
                # Filter out common words
                stop_words = {'yes', 'no', 'hi', 'hello', 'want', 'need', 'loan', 'apply'}
                if len(name) > 2 and name.lower() not in stop_words:
                    return name.title()
        
        # Check if it's just a name (2-4 words, all alphabetic)
        words = text.split()
        if 2 <= len(words) <= 4 and all(w.isalpha() for w in words):
            stop_words = {'yes', 'no', 'hi', 'hello', 'want', 'need', 'loan', 'apply', 'for', 'the', 'a'}
            if not any(w.lower() in stop_words for w in words):
                return ' '.join(w.title() for w in words)
        
        return None
    
    @staticmethod
    def extract_email(text: str) -> Optional[str]:
        """Extract email from text."""
        pattern = r'[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}'
        match = re.search(pattern, text)
        return match.group(0).lower() if match else None
    
    @staticmethod
    def extract_phone(text: str) -> Optional[str]:
        """Extract 10-digit Indian phone number."""
        cleaned = re.sub(r'[\s\-\(\)\.]', '', text)
        pattern = r'(?:\+91)?([6-9]\d{9})'
        match = re.search(pattern, cleaned)
        return match.group(1) if match else None
    
    @staticmethod
    def extract_amount(text: str) -> Optional[float]:
        """Extract monetary amount from text."""
        text = text.lower().replace(',', '').replace('₹', '').replace('rs', '').replace('inr', '').strip()
        
        # Handle lakhs: "5 lakh", "5lakh", "5L"
        lakh_match = re.search(r'(\d+(?:\.\d+)?)\s*(?:lakh|lac|l\b)', text)
        if lakh_match:
            return float(lakh_match.group(1)) * 100000
        
        # Handle thousands: "50k", "50 thousand"
        k_match = re.search(r'(\d+(?:\.\d+)?)\s*(?:k|thousand)\b', text)
        if k_match:
            return float(k_match.group(1)) * 1000
        
        # Plain number
        num_match = re.search(r'(\d+(?:\.\d+)?)', text)
        if num_match:
            return float(num_match.group(1))
        
        return None
    
    @staticmethod
    def extract_employment_type(text: str) -> Optional[str]:
        """Extract employment type."""
        text = text.lower()
        if any(w in text for w in ['salaried', 'salary', 'employee', 'job', 'working', 'employed']):
            return 'salaried'
        elif any(w in text for w in ['self-employed', 'self employed', 'freelance', 'freelancer', 'consultant']):
            return 'self-employed'
        elif any(w in text for w in ['business', 'owner', 'entrepreneur', 'company', 'shop']):
            return 'business'
        return None
    
    @staticmethod
    def extract_loan_purpose(text: str) -> Optional[str]:
        """Extract loan purpose."""
        text = text.lower()
        purposes = {
            'bike': ['bike', 'motorcycle', 'two wheeler', 'scooter', 'scooty'],
            'car': ['car', 'vehicle', 'four wheeler', 'automobile'],
            'home': ['home', 'house', 'flat', 'apartment', 'property', 'real estate'],
            'education': ['education', 'study', 'college', 'university', 'course', 'school', 'tuition'],
            'medical': ['medical', 'health', 'hospital', 'treatment', 'surgery', 'doctor'],
            'wedding': ['wedding', 'marriage', 'shaadi'],
            'travel': ['travel', 'trip', 'vacation', 'holiday', 'tour'],
            'personal': ['personal', 'emergency', 'urgent'],
            'business': ['business', 'startup', 'shop', 'inventory', 'working capital']
        }
        
        for purpose, keywords in purposes.items():
            if any(kw in text for kw in keywords):
                return purpose
        return None
    
    @staticmethod
    def extract_all(text: str, collected: dict) -> dict:
        """Extract all possible information from text."""
        extracted = {}
        
        if 'email' not in collected:
            email = SmartExtractor.extract_email(text)
            if email:
                extracted['email'] = email
        
        if 'phone' not in collected:
            phone = SmartExtractor.extract_phone(text)
            if phone:
                extracted['phone'] = phone
        
        if 'name' not in collected:
            name = SmartExtractor.extract_name(text)
            if name:
                extracted['name'] = name
        
        if 'employment_type' not in collected:
            emp = SmartExtractor.extract_employment_type(text)
            if emp:
                extracted['employment_type'] = emp
        
        if 'loan_purpose' not in collected:
            purpose = SmartExtractor.extract_loan_purpose(text)
            if purpose:
                extracted['loan_purpose'] = purpose
        
        # Extract amounts - determine if income or loan based on context
        text_lower = text.lower()
        amount = SmartExtractor.extract_amount(text)
        
        if amount:
            if 'monthly_income' not in collected:
                if any(w in text_lower for w in ['income', 'salary', 'earn', 'per month', 'monthly', 'month', 'pm']):
                    if 5000 <= amount <= 10000000:
                        extracted['monthly_income'] = amount
            
            if 'loan_amount' not in collected and 'monthly_income' not in extracted:
                if any(w in text_lower for w in ['loan', 'need', 'want', 'borrow', 'amount', 'require']):
                    if 10000 <= amount <= 50000000:
                        extracted['loan_amount'] = amount
        
        return extracted


class LoanApplication:
    """Represents a single loan application session."""
    
    def __init__(self, session_id: str):
        self.session_id = session_id
        self.request_id = str(uuid.uuid4())
        self.stage = 'greeting'
        self.collected_data = {}
        self.documents = []
        self.verification_status = None
        self.cibil_result = None
        self.sanction_result = None
        self.conversation_history = []
        self.created_at = datetime.now()
        self.current_field = None  # Track which field we're currently asking about
    
    def to_dict(self) -> dict:
        return {
            'session_id': self.session_id,
            'request_id': self.request_id,
            'stage': self.stage,
            'collected_data': self.collected_data,
            'documents': self.documents,
            'verification_status': self.verification_status,
            'cibil_result': self.cibil_result,
            'sanction_result': self.sanction_result
        }
    
    def get_missing_fields(self) -> list:
        return [f for f in REQUIRED_FIELDS if f not in self.collected_data]
    
    def is_data_complete(self) -> bool:
        return len(self.get_missing_fields()) == 0
    
    def get_missing_documents(self) -> list:
        return [d for d in REQUIRED_DOCUMENTS if d not in self.documents]
    
    def is_documents_complete(self) -> bool:
        return len(self.get_missing_documents()) == 0
    
    def is_fast_track_eligible(self) -> bool:
        """Check if loan qualifies for fast-track (loan <= 10% of income)."""
        income = self.collected_data.get('monthly_income', 0)
        loan = self.collected_data.get('loan_amount', 0)
        if income > 0 and loan > 0:
            return loan <= (income * FAST_TRACK_THRESHOLD)
        return False
    
    def get_required_documents(self) -> list:
        """Return required documents based on eligibility."""
        if self.is_fast_track_eligible():
            return FAST_TRACK_DOCUMENTS
        return REQUIRED_DOCUMENTS
    
    def get_missing_documents_smart(self) -> list:
        """Get missing documents based on fast-track eligibility."""
        required = self.get_required_documents()
        return [d for d in required if d not in self.documents]
    
    def is_documents_complete_smart(self) -> bool:
        """Check if all required documents are uploaded (considers fast-track)."""
        return len(self.get_missing_documents_smart()) == 0


class MasterAgent:
    """
    Orchestrates the agentic loan processing workflow.
    Uses smart rule-based extraction - no external LLM API required.
    """
    
    def __init__(self):
        self.applications: Dict[str, LoanApplication] = {}
        self.extractor = SmartExtractor()
    
    def get_or_create_application(self, session_id: str) -> LoanApplication:
        if session_id not in self.applications:
            self.applications[session_id] = LoanApplication(session_id)
            audit({'type': 'application_created', 'session_id': session_id})
        return self.applications[session_id]
    
    def handle_chat(self, session_id: str, user_message: str, language: str = 'en') -> dict:
        """Main entry point for chat interactions."""
        app = self.get_or_create_application(session_id)
        
        app.conversation_history.append({'role': 'user', 'content': user_message})
        audit({'type': 'chat_received', 'session_id': session_id, 'stage': app.stage})
        
        # Handle greeting stage
        if app.stage == 'greeting':
            msg_lower = user_message.lower()
            if any(w in msg_lower for w in ['hi', 'hello', 'hey', 'loan', 'apply', 'start', 'yes', 'want', 'need']):
                app.stage = 'collecting'
                app.current_field = 'name'
                response_msg = "🎉 Great! Let's get started with your loan application.\n\n" + REQUIRED_FIELDS['name']['prompt']
                return self._build_response(app, response_msg, 'none')
            else:
                response_msg = "👋 Welcome to the Agentic AI Loan System!\n\nI'm here to help you with your loan application. Would you like to apply for a loan today? Just say 'Yes' or 'Hi'!"
                return self._build_response(app, response_msg, 'none')
        
        # If workflow already completed/rejected
        if app.stage in ['completed', 'rejected']:
            return self._build_response(app, "Your application has already been processed. Start a new session for a new application.", 'none')
        
        # Extract information from user message
        extracted = self.extractor.extract_all(user_message, app.collected_data)
        
        # If we're asking for a specific field and didn't extract it, try harder
        if app.current_field and app.current_field not in extracted and app.current_field not in app.collected_data:
            # Direct value extraction based on current field
            value = self._extract_direct_value(app.current_field, user_message)
            if value:
                extracted[app.current_field] = value
        
        # Update collected data
        for key, value in extracted.items():
            app.collected_data[key] = value
            audit({'type': 'data_collected', 'session_id': session_id, 'field': key})
        
        # Generate response
        return self._generate_response(app, extracted)
    
    def _extract_direct_value(self, field: str, text: str) -> Optional[any]:
        """Try to extract a value directly when we know what field we're asking for."""
        text = text.strip()
        
        if field == 'name':
            # Accept any reasonable text as name
            if len(text) > 2 and len(text) < 100:
                words = text.split()
                if all(w.isalpha() for w in words) and len(words) <= 5:
                    return text.title()
        
        elif field == 'email':
            return SmartExtractor.extract_email(text)
        
        elif field == 'phone':
            return SmartExtractor.extract_phone(text)
        
        elif field == 'monthly_income':
            amount = SmartExtractor.extract_amount(text)
            if amount and 1000 <= amount <= 100000000:
                return amount
        
        elif field == 'loan_amount':
            amount = SmartExtractor.extract_amount(text)
            if amount and 1000 <= amount <= 500000000:
                return amount
        
        elif field == 'employment_type':
            emp = SmartExtractor.extract_employment_type(text)
            if emp:
                return emp
            # Direct match
            text_lower = text.lower().strip()
            if text_lower in ['salaried', 'self-employed', 'business']:
                return text_lower
        
        elif field == 'loan_purpose':
            purpose = SmartExtractor.extract_loan_purpose(text)
            if purpose:
                return purpose
            # Direct match
            text_lower = text.lower().strip()
            valid = ['bike', 'car', 'home', 'education', 'medical', 'wedding', 'travel', 'personal', 'business']
            if text_lower in valid:
                return text_lower
        
        return None
    
    def _generate_response(self, app: LoanApplication, extracted: dict) -> dict:
        """Generate appropriate response based on current state."""
        
        # Build acknowledgment for extracted data
        ack_parts = []
        if 'name' in extracted:
            ack_parts.append(f"Hello, {extracted['name']}! 👋")
        if 'email' in extracted:
            ack_parts.append(f"Email: {extracted['email']} ✓")
        if 'phone' in extracted:
            ack_parts.append(f"Phone: {extracted['phone']} ✓")
        if 'monthly_income' in extracted:
            ack_parts.append(f"Income: ₹{extracted['monthly_income']:,.0f}/month ✓")
        if 'loan_amount' in extracted:
            ack_parts.append(f"Loan: ₹{extracted['loan_amount']:,.0f} ✓")
        if 'employment_type' in extracted:
            ack_parts.append(f"Employment: {extracted['employment_type']} ✓")
        if 'loan_purpose' in extracted:
            ack_parts.append(f"Purpose: {extracted['loan_purpose']} ✓")
        
        acknowledgment = "\n".join(ack_parts)
        
        # Check missing fields
        missing = app.get_missing_fields()
        
        if missing:
            # Get next field to ask
            priority = ['name', 'email', 'phone', 'monthly_income', 'employment_type', 'loan_amount', 'loan_purpose']
            next_field = None
            for f in priority:
                if f in missing:
                    next_field = f
                    break
            
            app.current_field = next_field
            prompt = REQUIRED_FIELDS[next_field]['prompt']
            
            if acknowledgment:
                message = f"✅ {acknowledgment}\n\n{prompt}"
            else:
                message = prompt
            
            return self._build_response(app, message, 'none')
        
        # All data collected - check fast-track eligibility and request documents
        if not app.is_documents_complete_smart():
            app.stage = 'documents'
            app.current_field = None
            
            summary = self._format_summary(app.collected_data)
            
            # Check if fast-track eligible
            if app.is_fast_track_eligible():
                income = app.collected_data.get('monthly_income', 0)
                loan = app.collected_data.get('loan_amount', 0)
                message = f"""🚀 **FAST-TRACK ELIGIBLE!**

Great news! Since your loan amount (₹{loan:,.0f}) is less than 10% of your income (₹{income:,.0f}), you qualify for our fast-track approval!

{summary}

📄 **Only income proof required:**
• Income Proof (Salary slips / ITR)

Click the Income Proof button below to upload."""
                return self._build_response(app, message, 'request_documents_fast_track')
            else:
                message = f"""✅ **All details collected!**

{summary}

📄 **Please upload the following documents:**
• PAN Card
• Aadhar Card
• Income Proof (Salary slips / ITR)
• Bank Statement (Last 3 months)

Click the document buttons below to upload."""
                return self._build_response(app, message, 'request_documents')
        
        # All docs complete - trigger workflow
        return self._trigger_agentic_workflow(app)
    
    def _format_summary(self, data: dict) -> str:
        """Format collected data as summary."""
        labels = {
            'name': '👤 Name',
            'email': '📧 Email',
            'phone': '📱 Phone',
            'monthly_income': '💰 Monthly Income',
            'employment_type': '💼 Employment',
            'loan_amount': '🏦 Loan Amount',
            'loan_purpose': '🎯 Purpose'
        }
        
        lines = []
        for field, label in labels.items():
            if field in data:
                value = data[field]
                if field in ['monthly_income', 'loan_amount']:
                    value = f"₹{float(value):,.0f}"
                lines.append(f"{label}: {value}")
        
        return "\n".join(lines)
    
    def _trigger_agentic_workflow(self, app: LoanApplication) -> dict:
        """Trigger the complete agentic workflow: Verification → CIBIL → Sanction"""
        
        audit({'type': 'workflow_started', 'session_id': app.session_id, 'request_id': app.request_id})
        
        # Step 1: Verification
        app.stage = 'verification'
        verification_result = self.run_verification(app)
        
        if app.verification_status != 'verified':
            app.stage = 'rejected'
            return self._build_response(
                app,
                f"❌ **Verification Failed**\n\nReason: {verification_result.get('reason', 'Could not verify documents')}\n\nPlease contact support.",
                'rejected',
                workflow_result={'verification': verification_result}
            )
        
        # Step 2: CIBIL Check
        app.stage = 'cibil_check'
        cibil_result = self.run_cibil_check(app)
        
        if not cibil_result.get('eligible', True):
            app.stage = 'rejected'
            return self._build_response(
                app,
                f"❌ **Credit Check Failed**\n\nCIBIL Score: {cibil_result.get('cibil_score', 'N/A')}\n\nYou don't meet the minimum credit requirements.",
                'rejected',
                workflow_result={'verification': verification_result, 'cibil': cibil_result}
            )
        
        # Step 3: Sanction
        app.stage = 'sanction'
        sanction_result = self.run_sanction(app)
        
        if app.sanction_result.get('status') == 'approved':
            app.stage = 'completed'
            return self._build_response(
                app,
                f"""🎉 **CONGRATULATIONS! Your Loan is Approved!**

✅ CIBIL Score: {cibil_result.get('cibil_score', 750)}
✅ Loan Amount: ₹{float(app.collected_data.get('loan_amount', 0)):,.0f}
✅ Reference: {app.request_id[:8]}...

Your sanction letter will be sent to {app.collected_data.get('email', 'your email')}.

Thank you for choosing us! 🙏""",
                'approved',
                workflow_result={'verification': verification_result, 'cibil': cibil_result, 'sanction': sanction_result}
            )
        else:
            app.stage = 'rejected'
            return self._build_response(
                app,
                f"❌ **Loan Rejected**\n\nReason: {app.sanction_result.get('reason', 'Does not meet criteria')}",
                'rejected',
                workflow_result={'verification': verification_result, 'cibil': cibil_result, 'sanction': sanction_result}
            )
    
    def _build_response(self, app: LoanApplication, message: str, action: str, workflow_result: dict = None) -> dict:
        """Build standardized response."""
        app.conversation_history.append({'role': 'assistant', 'content': message})
        
        return {
            'session_id': app.session_id,
            'request_id': app.request_id,
            'message': message,
            'stage': app.stage,
            'collected_data': app.collected_data,
            'documents': app.documents,
            'missing_fields': app.get_missing_fields(),
            'missing_documents': app.get_missing_documents(),
            'action': action,
            'workflow_result': workflow_result,
            'loan_approved': app.sanction_result and app.sanction_result.get('status') == 'approved',
            'sanction_details': app.sanction_result
        }
    
    def add_document(self, session_id: str, document_type: str) -> dict:
        """Add document and trigger workflow if complete."""
        app = self.get_or_create_application(session_id)
        
        if document_type not in app.documents:
            app.documents.append(document_type)
            audit({'type': 'document_added', 'session_id': session_id, 'document': document_type})
        
        # Check if all documents + data complete AND workflow not already triggered
        # Use smart document check that considers fast-track eligibility
        workflow_already_run = app.stage in ['processing', 'completed', 'approved', 'rejected']
        if app.is_data_complete() and app.is_documents_complete_smart() and not workflow_already_run:
            audit({'type': 'all_documents_received', 'session_id': session_id, 'fast_track': app.is_fast_track_eligible()})
            app.stage = 'processing'  # Mark as processing to prevent duplicate triggers
            workflow_response = self._trigger_agentic_workflow(app)
            return {
                'documents': app.documents,
                'missing': app.get_missing_documents_smart(),
                'complete': True,
                'fast_track': app.is_fast_track_eligible(),
                'workflow_triggered': True,
                'workflow_response': workflow_response
            }
        
        return {
            'documents': app.documents,
            'missing': app.get_missing_documents_smart(),
            'complete': app.is_documents_complete_smart(),
            'fast_track': app.is_fast_track_eligible()
        }
    
    def run_verification(self, app: LoanApplication) -> dict:
        """Run KYC verification via n8n workflow."""
        audit({'type': 'verification_started', 'session_id': app.session_id})
        
        data = {
            'request_id': app.request_id,
            'documents': app.documents,
            **app.collected_data
        }
        
        result = call_n8n_workflow('verify', data)
        app.verification_status = result.get('status', 'verified')  # Default verified for demo
        
        audit({'type': 'verification_complete', 'session_id': app.session_id, 'status': app.verification_status})
        return result
    
    def run_cibil_check(self, app: LoanApplication) -> dict:
        """Run CIBIL credit check via n8n workflow."""
        audit({'type': 'cibil_started', 'session_id': app.session_id})
        
        data = {'request_id': app.request_id, **app.collected_data}
        result = call_n8n_workflow('cibil_check', data)
        app.cibil_result = result
        
        audit({'type': 'cibil_complete', 'session_id': app.session_id, 'score': result.get('cibil_score')})
        return result
    
    def run_sanction(self, app: LoanApplication) -> dict:
        """Run loan sanction via n8n workflow."""
        audit({'type': 'sanction_started', 'session_id': app.session_id})
        
        data = {
            'request_id': app.request_id,
            'verification': app.verification_status,
            'cibil': app.cibil_result,
            **app.collected_data
        }
        
        result = call_n8n_workflow('sanction', data)
        app.sanction_result = result.get('result', result)
        
        if app.sanction_result.get('status') == 'approved':
            self.save_sanction_letter(app)
        
        audit({'type': 'sanction_complete', 'session_id': app.session_id, 'status': app.sanction_result.get('status')})
        return result
    
    def save_sanction_letter(self, app: LoanApplication):
        """Save encrypted sanction letter."""
        try:
            letter = f"""
================================================================================
                          LOAN SANCTION LETTER
================================================================================

Date: {datetime.now().strftime('%Y-%m-%d %H:%M')}
Reference: {app.request_id}

Dear {app.collected_data.get('name', 'Customer')},

Your loan application has been APPROVED.

LOAN DETAILS:
Amount: ₹{float(app.collected_data.get('loan_amount', 0)):,.0f}
Purpose: {app.collected_data.get('loan_purpose', 'Personal').title()}
CIBIL Score: {app.cibil_result.get('cibil_score', 750) if app.cibil_result else 'N/A'}

Amount will be disbursed within 24-48 hours.

Thank you for choosing Agentic AI Loan System.

================================================================================
"""
            enc = encrypt_value(letter)
            filename = os.path.join(LETTERS_DIR, f"{app.request_id}.enc")
            with open(filename, 'wb') as f:
                f.write(enc if isinstance(enc, bytes) else str(enc).encode('utf-8'))
            app.sanction_result['letter_path'] = filename
            audit({'type': 'letter_saved', 'request_id': app.request_id})
        except Exception as e:
            audit({'type': 'letter_save_error', 'error': str(e)})
    
    def get_application_status(self, session_id: str) -> dict:
        """Get application status."""
        if session_id not in self.applications:
            return {'error': 'Application not found'}
        return self.applications[session_id].to_dict()
    
    def handle_request(self, request_id: str, payload: Dict) -> Dict:
        """Legacy method for direct processing."""
        session_id = payload.get('session_id', request_id)
        app = self.get_or_create_application(session_id)
        app.request_id = request_id
        app.collected_data.update(payload)
        app.documents = REQUIRED_DOCUMENTS
        return self._trigger_agentic_workflow(app)
    
    def handle_request_async(self, request_id: str, payload: Dict):
        t = threading.Thread(target=self.handle_request, args=(request_id, payload))
        t.start()


# Singleton instance
master_agent = MasterAgent()
