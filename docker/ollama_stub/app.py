from flask import Flask, request, jsonify
app = Flask(__name__)

@app.route('/v1/generate', methods=['POST'])
def generate():
    data = request.get_json() or {}
    prompt = data.get('prompt','')
    # very small stub response
    return jsonify({'text': f'Response to prompt (stub): {prompt[:200]}', 'model': data.get('model')})

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5000)
