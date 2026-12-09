import type { Draft } from './types';

/**
 * Ready-made questionnaires for people who want to see the pipeline run
 * without typing. The numbers are illustrative, not measured results; the UI
 * says so wherever a sample is offered.
 */
export type Sample = {
  id: string;
  title: string;
  field: string;
  blurb: string;
  /** Tailwind text colour class for the card accent. */
  tone: 'text-lavender' | 'text-orig' | 'text-para' | 'text-copy';
  draft: Partial<Draft>;
};

const SAMPLE_AUTHOR = [{ name: 'Sample Author', email: '', department: 'Department of Computer Science', institution: 'Kraper Demo University' }];

export const SAMPLES: Sample[] = [
  {
    id: 'fake-news',
    title: 'Fake news detection with a hybrid CNN-LSTM',
    field: 'Natural Language Processing',
    blurb: 'Reads wording and sentence order to flag misinformation in 45 ms per article.',
    tone: 'text-lavender',
    draft: {
      authors: SAMPLE_AUTHOR,
      research_topic: 'Detecting fake news on social media with a hybrid CNN-LSTM model',
      domain: 'Natural Language Processing',
      research_type: 'Experimental/Empirical',
      completion_status: 'Completed',
      problem_statement: 'False news spreads faster than corrections on social platforms and shapes public opinion before fact-checkers can respond. Manual fact-checking does not scale to millions of posts per day, and keyword filters miss reworded claims.',
      contribution: 'A hybrid CNN-LSTM classifier that reads both the wording of a post and the order of its sentences, reaching 94.2% accuracy on FakeNewsNet while running in 45 ms per article.',
      approach: 'Overview:\nWord embeddings feed a convolutional layer that picks up local phrasing cues; an LSTM then models how claims unfold across the article.\n\nWorkflow (input → output):\nRaw article → tokenisation and GloVe embeddings → 1D CNN with max pooling → bidirectional LSTM → dense layer → real / fake probability.\n\nAlgorithms & why:\nCNN for n-gram style features, BiLSTM for long-range context, dropout of 0.5 against overfitting.',
      data_and_tools: 'FakeNewsNet (PolitiFact and GossipCop), 23,196 labelled articles, 80/10/10 split. Python 3.11, TensorFlow 2.15, trained on a single T4 GPU in Google Colab.',
      baselines: 'Compared against an SVM on TF-IDF features, a plain LSTM, and fine-tuned BERT-base. Earlier work relies on hand-crafted features or ignores sentence order.',
      results: 'Accuracy 94.2% vs 87.3% for BERT-base and 72.1% for the SVM. F1 0.93. Inference 45 ms per article vs 210 ms for BERT-base.',
      interpretation: 'Combining local phrasing with sentence order catches reworded claims that keyword models miss, and the smaller model is fast enough for live moderation queues.',
      limitations_and_future: 'Only English text was tested. Images and user networks are ignored. Next: multilingual training, adding propagation graphs, and testing on newer 2025 datasets.',
    },
  },
  {
    id: 'phishing',
    title: 'Phishing email detection with a distilled transformer',
    field: 'Cybersecurity',
    blurb: 'A 6-layer transformer that runs on a mail gateway CPU and catches look-alike domains.',
    tone: 'text-copy',
    draft: {
      authors: SAMPLE_AUTHOR,
      research_topic: 'Lightweight phishing email detection with a distilled transformer for mail gateways',
      domain: 'Cybersecurity',
      research_type: 'Experimental/Empirical',
      completion_status: 'Completed',
      problem_statement: 'Phishing emails remain the most common entry point for account takeover and ransomware. Rule-based filters miss newly registered look-alike domains and reworded lures, while large language models are too slow and costly to run on every message at a mail gateway.',
      contribution: 'A 6-layer distilled transformer that combines email body text with URL character features, reaching an F1 of 0.962 while classifying a message in 8 ms on a single CPU core.',
      approach: 'Overview:\nThe body text goes through a distilled transformer; every URL in the email is encoded separately with a character-level CNN, and the two views are fused before classification.\n\nWorkflow (input → output):\nRaw email → header and body parsing → URL extraction → transformer encoding of the body and char-CNN encoding of URLs → concatenation → linear layer → phishing / legitimate score.\n\nAlgorithms & why:\nKnowledge distillation from a 12-layer teacher keeps accuracy while halving depth; the char-CNN captures look-alike spellings such as paypa1.com that word tokenisers split poorly.',
      data_and_tools: 'Nazario phishing corpus combined with the Enron ham emails, 41,300 messages in total, 70/15/15 split stratified by sender domain. PyTorch 2.3, Hugging Face Transformers, ONNX Runtime for CPU inference on an Intel Xeon core.',
      baselines: 'Compared against a TF-IDF logistic regression filter, a random forest on hand-crafted URL features, and the full 12-layer teacher model. Prior work treats URLs and text separately or depends on blocklists that lag behind new domains.',
      results: 'F1 0.962 vs 0.968 for the 12-layer teacher, 0.911 for the random forest and 0.874 for logistic regression. Inference 8 ms per email vs 31 ms for the teacher. False positive rate 0.6%.',
      interpretation: 'Fusing URL characters with body semantics recovers almost all of the teacher\'s accuracy at a quarter of the latency, which makes per-message scanning affordable at gateway scale.',
      limitations_and_future: 'The corpus is English-only and partly dated; attachments and images are not analysed. Future work: multilingual lures, attachment features, and adversarial robustness against character substitutions.',
    },
  },
  {
    id: 'crop-disease',
    title: 'Offline crop disease diagnosis on low-cost phones',
    field: 'Computer Vision',
    blurb: 'MobileNetV3 with on-device quantisation, built for farms with no signal.',
    tone: 'text-orig',
    draft: {
      authors: SAMPLE_AUTHOR,
      research_topic: 'Offline plant disease diagnosis on low-cost smartphones using a quantised MobileNetV3',
      domain: 'Computer Vision',
      research_type: 'Design/Implementation',
      completion_status: 'Completed',
      problem_statement: 'Smallholder farmers lose a large share of their harvest to leaf diseases that are treatable when caught early. Expert agronomists are scarce in rural areas, and cloud-based diagnosis apps fail where mobile data is unreliable or expensive.',
      contribution: 'An Android application that diagnoses 38 leaf disease classes fully offline with a quantised MobileNetV3, reaching 96.1% top-1 accuracy with a 4.2 MB model and 120 ms inference on a budget phone.',
      approach: 'Overview:\nA MobileNetV3-Small network is fine-tuned on leaf images, quantised to 8-bit integers and shipped inside an Android app with a guided camera capture screen.\n\nWorkflow (input → output):\nCamera frame → leaf framing guide and blur check → resize to 224×224 → int8 MobileNetV3 inference → top-3 diseases with confidence → treatment card from a local database.\n\nAlgorithms & why:\nTransfer learning from ImageNet for data efficiency, post-training int8 quantisation to cut size and latency, and a Laplacian blur filter so poor photos are retaken instead of misclassified.',
      data_and_tools: 'PlantVillage dataset, 54,305 images across 38 classes, 80/10/10 split, plus 1,200 field photos collected for testing. TensorFlow 2.15, TensorFlow Lite, Kotlin, tested on a Redmi 9A with 2 GB RAM.',
      baselines: 'Compared against ResNet-50, EfficientNet-B0 and an unquantised MobileNetV3. Existing apps need a network connection or use models too large for entry-level phones.',
      results: 'Top-1 accuracy 96.1% vs 97.4% for ResNet-50 and 96.8% for EfficientNet-B0. Model size 4.2 MB vs 98 MB for ResNet-50. Inference 120 ms on the Redmi 9A. Accuracy on field photos 88.5%.',
      interpretation: 'Quantisation costs under one point of accuracy while making the model small and fast enough for phones that farmers actually own; the gap on field photos shows that lab images overstate real-world performance.',
      limitations_and_future: 'Field accuracy drops under strong shadows and with multiple diseases on one leaf. Next: collecting more field images, adding severity estimation, and supporting local languages in the treatment cards.',
    },
  },
  {
    id: 'smart-grid',
    title: 'Federated load forecasting for smart homes',
    field: 'Energy Systems',
    blurb: 'Predicts household demand without raw meter data ever leaving the home.',
    tone: 'text-para',
    draft: {
      authors: SAMPLE_AUTHOR,
      research_topic: 'Privacy-preserving household energy load forecasting with federated learning',
      domain: 'Energy Systems',
      research_type: 'Simulation-based',
      completion_status: 'Partially complete',
      problem_statement: 'Utilities need accurate short-term household load forecasts to balance renewable supply, but smart meter readings reveal when people are home, asleep or away. Centralising this data creates privacy and regulatory risks, and many households opt out of sharing it.',
      contribution: 'A federated LSTM forecasting scheme in which each home trains locally and only shares clipped, noised model updates, reaching a day-ahead MAPE of 9.8% compared with 8.9% for a centrally trained model.',
      approach: 'Overview:\nEach simulated home trains a small LSTM on its own meter history; a coordinator averages the updates with FedAvg and adds differential privacy noise before broadcasting the new global model.\n\nWorkflow (input → output):\nHourly meter readings and weather → local normalisation → local LSTM training for 2 epochs → clipped update with Gaussian noise → FedAvg aggregation → global model → next-day 24-hour forecast per home.\n\nAlgorithms & why:\nLSTM for daily and weekly seasonality, FedAvg because it tolerates homes dropping out, and differential privacy with epsilon 4 to bound what any single update reveals.',
      data_and_tools: 'London Smart Meters dataset, 1,000 households with hourly readings over 12 months, last 2 months held out for testing. Simulation in Python with Flower 1.8 and PyTorch 2.3 on a single workstation.',
      baselines: 'Compared against a centrally trained LSTM, per-home local LSTMs without federation, and seasonal naive forecasting. Earlier federated studies omit privacy noise or test on fewer than 100 homes.',
      results: 'Day-ahead MAPE 9.8% for the federated model vs 8.9% for the central LSTM, 13.4% for local-only models and 17.2% for seasonal naive. Communication 1.1 MB per home per round over 50 rounds.',
      interpretation: 'Federation recovers most of the accuracy of central training while keeping raw readings at home; homes with short histories gain the most because they borrow patterns learned elsewhere.',
      limitations_and_future: 'Results come from simulation, not deployed meters, and the privacy noise is tuned for one epsilon value. Remaining work: a field pilot with real devices, testing on heat-pump households, and studying fairness across income groups.',
    },
  },
];

export const sampleById = (id: string | null | undefined) => SAMPLES.find((s) => s.id === id);
